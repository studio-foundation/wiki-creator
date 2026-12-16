#!/usr/bin/env python3
"""
Stage 2: spaCy Entity Extraction
Script executor interface: reads JSON from stdin, writes JSON to stdout.

Input (via Studio context):
  additional_context: YAML string with spacy_model
  previous_outputs.section-filter: { title, author, chapters: [{id, title, content}] }
    (front matter tagged; falls back to epub-parse when section-filter is absent)

Output (stdout — passed to entity-resolution as previous_stage_output):
  {
    "entities_for_resolution": {
      "entity_001": { "type": "PERSON", "raw_mentions": ["David Martín"], "first_seen": "ch01" }
    }
  }

Side effects (files written to project root):
  persons_full.json, places_full.json, orgs_full.json — full entity registry split by type,
  read by wiki-generation via repo_manager-read_file.

Standalone test mode:
  python scripts/entity_extraction.py --test
  Runs on hardcoded English chapters, prints entity count + 3-entity sample.
  Does not write persons_full.json, places_full.json, or orgs_full.json.
"""

import functools
import hashlib
import json
import re
import sys
from pathlib import Path
import yaml
from spacy.tokens import Span

PROJECT_ROOT = Path(__file__).resolve().parents[1]
from wiki_creator import studio_io
from wiki_creator.canonicalize import canonical_tokens, fold_tokens, fold_vocabulary
from wiki_creator.chapters import is_frontmatter_chapter
from wiki_creator.coverage import log_drop
from wiki_creator.entity_taxonomy import (
    full_registry_files,
    gliner_label_map,
    ner_label_map,
    ner_types,
)
from wiki_creator.lang import book_language as _book_language, load_lang_config as _load_lang_config
from wiki_creator.ner import EXTRACTION_CONFIG_FILE, extraction_fingerprint
from wiki_creator.ner import ner_config as _ner_config
from wiki_creator.nlp.loader import (
    ensure_sentencizer as _ensure_sentencizer,
    load_spacy_model_with_fallback as _load_spacy_model_with_fallback,
    log_pipeline as _log_pipeline,
)
from wiki_creator.types import EntityFull


DEFAULT_MIN_MENTIONS_ABSOLUTE = 3


def _get_min_mentions_absolute(input_data: dict) -> int:
    """Parse min_mentions_absolute from YAML config with safe fallback."""
    value = input_data.get("min_mentions_absolute", DEFAULT_MIN_MENTIONS_ABSOLUTE)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if "min_mentions_absolute" in input_data:
        print(
            f"[WARN] invalid min_mentions_absolute={value!r}; "
            f"falling back to {DEFAULT_MIN_MENTIONS_ABSOLUTE}",
            file=sys.stderr,
        )
    return DEFAULT_MIN_MENTIONS_ABSOLUTE


def _entity_total_mentions(entity: dict) -> int:
    """Return entity total mentions, preferring mention_count when available."""
    mention_count = entity.get("mention_count")
    if isinstance(mention_count, int) and mention_count >= 0:
        return mention_count
    return sum(len(mentions) for mentions in entity.get("mentions_by_chapter", {}).values())


def filter_entities_by_min_mentions(
    entities_full: dict, min_mentions_absolute: int, role_seed_keys: frozenset[str] = frozenset()
) -> dict:
    """Keep only entities whose total mentions are >= min_mentions_absolute.

    An entity synthesized from a declared `roles_naming_one_character` word
    (STU-778 — e.g. a character named only "Father", never a proper noun) is
    exempt: the floor exists to drop noise on ordinarily-mentioned characters,
    not to re-apply a frequency test to a role the book editor already vouched
    for as naming one character.
    """
    kept = {}
    for entity_id, entity in entities_full.items():
        total = _entity_total_mentions(entity)
        name = (entity.get("raw_mentions") or [entity_id])[0]
        if total >= min_mentions_absolute or name.strip().lower() in role_seed_keys:
            kept[entity_id] = entity
        else:
            log_drop("entity-extraction.min_mentions", name, total, f"below min_mentions_absolute ({min_mentions_absolute})")
    return kept


def _audit_ner_labels(nlp) -> None:
    """
    Warn (never raise) if the loaded model can emit NER labels that the
    extraction filter would silently drop — i.e. labels in neither
    KEPT_LABELS nor IGNORED_LABELS. Guards against a custom ontology
    being half-disconnected again (STU-439).
    """
    if "ner" not in nlp.pipe_names:
        return
    unknown = sorted(set(nlp.get_pipe("ner").labels) - KEPT_LABELS - IGNORED_LABELS)
    if unknown:
        print(
            "[WARN] NER model emits labels outside KEPT_LABELS/IGNORED_LABELS; "
            f"these entities will be dropped: {', '.join(unknown)}",
            file=sys.stderr,
        )


def _warn_if_no_pos_tagger(nlp) -> None:
    """
    The _BAD_POS filters in _is_valid_span need POS annotation. Fine-tuned
    ['tok2vec','ner'] models have no tagger, so those filters cannot apply.
    Make that explicit instead of silent (STU-439).
    """
    if not any(p in nlp.pipe_names for p in ("tagger", "morphologizer")):
        print(
            "[WARN] POS filters disabled: model has no tagger/morphologizer, "
            "_BAD_POS span filtering will not apply",
            file=sys.stderr,
        )

# Map every NER label we can type to its canonical entity type. The authority is
# base.yaml#entity_types ``ner_labels`` (STU-505) — covers both standard spaCy
# models (PER/LOC/GPE/FAC/ORG/NORP/PERSON) and the custom fantasy-NER model
# (wiki-ner-en: PERSON/PLACE/FACTION/ORG/EVENT). FACTION is first-order now: it
# is no longer retagged to ORG.
LABEL_TO_TYPE = ner_label_map()

# Stock-model labels we deliberately do NOT extract. Kept explicit so the
# load-time audit (_audit_ner_labels) can tell "intentionally dropped"
# from "silently disconnected" (STU-439).
# en_core_web_*: numerics/dates/works.  fr_core_news_*: MISC, but for a bare
# name the book also names as a person (STU-2340).
IGNORED_LABELS = {
    "CARDINAL", "DATE", "TIME", "MONEY", "PERCENT", "QUANTITY", "ORDINAL",
    "LANGUAGE", "LAW", "PRODUCT", "WORK_OF_ART", "MISC",
}
# Keep any label we know how to type — derived so the two can never drift.
KEPT_LABELS = frozenset(LABEL_TO_TYPE)

CUE_WORDS_DIR = PROJECT_ROOT / "wiki_creator" / "cue_words"

# Load language-specific word lists from cue_words JSON files.
# FALSE_POSITIVE_WORDS: French-only; loaded from fr.json at import time.
# COORDINATION_CONNECTORS: merged EN+FR (both languages use coordinating conjunctions).
# FIRST_PERSON_ARTIFACT_TAILS_EN: English-only OCR artifact patterns.
_en_lang_cfg = _load_lang_config("en")
_fr_lang_cfg = _load_lang_config("fr")

FALSE_POSITIVE_WORDS: frozenset[str] = frozenset(_fr_lang_cfg.get("false_positive_words", []))
POSSESSIVE_DETERMINERS: frozenset[str] = frozenset(_fr_lang_cfg.get("possessive_determiners", []))
COORDINATION_CONNECTORS: frozenset[str] = frozenset(
    _en_lang_cfg.get("coordination_connectors", [])
) | frozenset(_fr_lang_cfg.get("coordination_connectors", []))
FIRST_PERSON_ARTIFACT_TAILS_EN: frozenset[str] = frozenset(
    _en_lang_cfg.get("first_person_artifact_tails", [])
)



def _resolve_cue_words_language(default_language: str, override: str | None) -> str:
    """
    Resolve cue-word language.
    Accepted override values: auto, en, fr, all; anything else (including auto)
    falls back to *default_language* (the book language resolved from YAML).
    """
    if override is None:
        return default_language

    value = str(override).strip().lower()
    if value in {"auto", ""}:
        return default_language
    if value in {"en", "fr", "es", "all"}:
        return value
    print(
        f"[WARN] invalid cue_words_language={override!r}; "
        f"falling back to book language ({default_language})",
        file=sys.stderr,
    )
    return default_language


def _load_single_cue_words_file(language: str) -> dict[str, frozenset[str]]:
    """Load one cue-word JSON file; degrade to empty lists if unreadable.

    The JSON packs (cue_words/<lang>.json) are the single source of truth — there
    is no hardcoded fallback vocabulary (STU-518); a missing/broken file yields
    empty cue-word sets rather than a stale Python copy.
    """
    path = CUE_WORDS_DIR / f"{language}.json"
    data: dict = {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    speech_verbs = frozenset(data.get("speech_verbs", []))
    speech_verb_positions = data.get("speech_verb_positions", [])
    return {
        "place_cue_words": frozenset(data.get("place_cue_words", [])),
        "person_cue_words": frozenset(data.get("person_cue_words", [])),
        "place_prepositions": frozenset(data.get("place_prepositions", [])),
        "event_suffixes": frozenset(data.get("event_suffixes", [])),
        "demonyms": frozenset(
            word + ending
            for word in data.get("demonyms", [])
            for ending in ("", "s")
        ),
        "surname_titles": frozenset(data.get("surname_titles", [])),
        "person_prepositions": frozenset(data.get("person_prepositions", [])),
        "business_nouns": frozenset(data.get("business_nouns", [])),
        "name_connectors": frozenset(data.get("name_connectors", [])),
        "non_group_person_nouns": frozenset(data.get("non_group_person_nouns", [])),
        "ranks": frozenset(data.get("masculine_ranks", []) + data.get("feminine_ranks", [])),
        "determiners": frozenset(data.get("determiners", [])),
        "speech_verbs_before": speech_verbs if "before" in speech_verb_positions else frozenset(),
        "speech_verbs_after": speech_verbs if "after" in speech_verb_positions else frozenset(),
        "possessive_suffixes": frozenset(data.get("possessive_suffixes", [])),
    }


def _load_cue_words(language: str) -> dict[str, frozenset[str]]:
    """Load cue words for 'en', 'fr', or merged 'all'."""
    if language == "all":
        en = _load_single_cue_words_file("en")
        fr = _load_single_cue_words_file("fr")
        return {
            key: en[key] | fr[key]
            for key in (
                "place_cue_words", "person_cue_words", "place_prepositions", "event_suffixes",
                "demonyms", "surname_titles", "person_prepositions", "business_nouns", "name_connectors",
                "non_group_person_nouns",
                "ranks", "determiners", "speech_verbs_before", "speech_verbs_after",
                "possessive_suffixes",
            )
        }
    if language in {"en", "fr", "es"}:
        return _load_single_cue_words_file(language)
    # Safe fallback
    return _load_single_cue_words_file("en")



# POS tags that disqualify a span from being a named entity.
# Capitalized verb/adjective/adverb at sentence start is a common false positive
# in French dialogue (e.g. "— Regarde", "— Avez-vous", "— Sériez-vous").
# PRON: a zero-shot NER asked for `person name` types a sentence-initial "She" as
# PERSON (STU-521), and no other filter catches it — it is capitalised, over 3
# chars, and far too frequent for min_mentions to drop.
_BAD_POS: frozenset[str] = frozenset({"VERB", "AUX", "ADJ", "ADV", "PRON"})


def _is_valid_span(span) -> bool:
    """
    Return True if the spaCy span looks like a proper-noun entity.

    For mono-token spans: reject if the token's POS is a verb, aux, adjective, or adverb.
    For multi-token spans: use the syntactic head (span.root); reject if its POS is bad.

    Additionally, rejects spans that are immediately preceded by a dialogue dash (—).
    French NER models often misclassify sentence-initial verbs/adjectives after dialogue
    dashes as PROPN (e.g. "— Regarde" → PER with pos=PROPN). The preceding dash is the
    reliable signal since POS tagging itself is confused in these contexts.

    Tagger-less pipelines (e.g. fine-tuned ['tok2vec','ner'] models) carry no
    POS annotation; the _BAD_POS checks are then deliberately skipped
    (warned once at load time by _warn_if_no_pos_tagger). The dialogue-dash
    rejection below does not depend on POS and always applies.
    """
    tokens = list(span)
    # Tagger-less pipelines (e.g. fine-tuned ['tok2vec','ner'] models) carry no
    # POS annotation; the _BAD_POS checks are then deliberately skipped
    # (warned once at load time by _warn_if_no_pos_tagger). The dialogue-dash
    # rejection below does not depend on POS and always applies.
    has_pos = span.doc.has_annotation("POS")
    if len(tokens) == 1:
        tok = tokens[0]
        if has_pos and tok.pos_ in _BAD_POS:
            return False
        # Reject if immediately preceded by a dialogue dash (French dialogue marker)
        if tok.i > 0 and span.doc[tok.i - 1].text in {"—", "–", "-"}:
            return False
    else:
        head = span.root
        if has_pos and head.pos_ in _BAD_POS:
            return False
        # Reject multi-token spans that start immediately after a dialogue dash
        if span.start > 0 and span.doc[span.start - 1].text in {"—", "–", "-"}:
            return False
    return True


def _is_valid_mention(text: str) -> bool:
    """
    Return True if `text` looks like a valid proper-noun mention.

    Rejects:
    - Strings shorter than 3 characters (single letters, "Ah", "II", etc.)
    - Strings whose first non-whitespace character is not an uppercase letter
      (lowercase verbs, dash-prefixed dialog fragments, punctuation artifacts)
    - Single-word strings that match FALSE_POSITIVE_WORDS (French salutations,
      standalone titles, functional words captured via initial uppercase).
      Multi-word entities like "Le Cher" or "Monsieur Lefebvre" are not blocked.
    - A possessive plus a FALSE_POSITIVE_WORDS form of address ("Son Éminence").
    """
    stripped = text.strip()
    if len(stripped) < 3:
        return False
    if not stripped[0].isupper():
        return False
    # Reject coordinated multi-name artifacts: "X and Y", "X et Y", etc.
    tokens = stripped.split()
    if len(tokens) >= 3:
        for i in range(1, len(tokens) - 1):
            if tokens[i].lower() not in COORDINATION_CONNECTORS:
                continue
            left, right = tokens[i - 1], tokens[i + 1]
            if left[:1].isupper() and right[:1].isupper():
                return False
    if (
        len(tokens) == 2
        and tokens[0].lower() in POSSESSIVE_DETERMINERS
        and tokens[1].lower() in FALSE_POSITIVE_WORDS
    ):
        return False
    if " " not in stripped:
        lowered = stripped.lower()
        if lowered in FALSE_POSITIVE_WORDS:
            return False
        # Reject collapsed first-person artifacts like "Iwould", "Isuppose", etc.
        if lowered.startswith("i") and lowered[1:] in FIRST_PERSON_ARTIFACT_TAILS_EN:
            return False
    return True


@functools.lru_cache(maxsize=32)
def _word_set_pattern(words: frozenset, hyphen_bound: bool = True) -> "re.Pattern | None":
    """Compile a word-boundary alternation for a cue-word set.

    Whole-word matching only: 'sea' must not hit 'seawall', 'port' must not
    hit 'important', 'miss' must not hit 'mission'. Cached per frozenset —
    cue-word sets are loaded once and reused across the whole registry.
    """
    if not words:
        return None
    alternation = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    if not hyphen_bound:
        return re.compile(rf"(?<![\w-])(?:{alternation})(?![\w-])")
    return re.compile(rf"\b(?:{alternation})\b")


# A cue farther from the mention than this is about someone else in the sentence (STU-2350).
CUE_WINDOW_WORDS = 3


def _near_words(before: str, after: str) -> str:
    """The CUE_WINDOW_WORDS words on each side of a mention, as one string."""
    left = before.split()[-CUE_WINDOW_WORDS:]
    right = after.split()[:CUE_WINDOW_WORDS]
    return " ".join(left) + " | " + " ".join(right)


def _retag_entity_type_from_context(
    entity: dict,
    cue_words: dict[str, frozenset[str]] | None = None,
) -> str:
    """
    Conservative type correction for frequent PERSON/ORG/PLACE false positives.

    Only for a model that types by shape: it repairs spaCy's habit of typing an
    unmemorised proper noun as ORG. Books declaring `ner.invented_names` skip it
    — see the caller (STU-537).

    Uses lexical cues from mention contexts to retag PERSON entities as EVENT
    when evidence is strong, and ORG/PLACE entities as PERSON when person
    cues dominate. It no longer retags PERSON to PLACE: the custom NER model
    now labels places directly, so a model-asserted PERSON is trusted even
    when its introduction is place-dense (e.g. a person found on a riverbank).
    All cue matching is whole-word (boundary-anchored) — substring matching
    retagged every protagonist of place-heavy prose ('sea' in 'seawall',
    'port' in 'Port Saffron').
    """
    current = entity.get("type", "OTHER")
    if current not in {"PERSON", "PLACE", "ORG"}:
        return current
    if cue_words is None:
        cue_words = _load_cue_words("all")

    mentions = [m.strip() for m in entity.get("raw_mentions", []) if m and m.strip()]
    if not mentions:
        return current
    mention = mentions[0]
    mention_l = mention.lower()
    mention_re = re.compile(rf"\b{re.escape(mention_l)}\b")
    place_cues_re = _word_set_pattern(frozenset(cue_words["place_cue_words"]))
    # A hyphen binds a title into a place's name: 'dame' in 'Notre-Dame' (STU-2347).
    person_cues_re = _word_set_pattern(frozenset(cue_words["person_cue_words"]), hyphen_bound=False)
    # 'roi d'Alger' names a person by a place: the cue is no evidence for Alger.
    person_of_re = None
    if cue_words["person_cue_words"] and cue_words["name_connectors"]:
        cues = "|".join(re.escape(c) for c in sorted(cue_words["person_cue_words"], key=len, reverse=True))
        connectors = "|".join(
            re.escape(c[:-1]) + "['’]" if c.endswith("'") else re.escape(c) + r"\s+"
            for c in sorted(cue_words["name_connectors"], key=len, reverse=True)
        )
        person_of_re = re.compile(rf"(?<![\w-])(?:{cues})\s+(?:{connectors})+$")

    place_score = 0
    event_score = 0
    person_score = 0

    event_cue_hits = 0
    place_preps = "|".join(
        re.escape(p) for p in sorted(cue_words["place_prepositions"], key=len, reverse=True)
    )
    event_suffixes = "|".join(
        re.escape(e) for e in sorted(cue_words["event_suffixes"], key=len, reverse=True)
    )
    verbs_after = "|".join(
        re.escape(v) for v in sorted(cue_words["speech_verbs_after"], key=len, reverse=True)
    )
    verbs_before = "|".join(
        re.escape(v) for v in sorted(cue_words["speech_verbs_before"], key=len, reverse=True)
    )
    determiners = "|".join(
        re.escape(d) for d in sorted(cue_words["determiners"], key=len, reverse=True)
    )
    person_preps = "|".join(
        re.escape(p) for p in sorted(cue_words["person_prepositions"], key=len, reverse=True)
    )
    possessives = "|".join(
        re.escape(p) for p in sorted(cue_words["possessive_suffixes"], key=len, reverse=True)
    )

    for chapter_mentions in entity.get("mentions_by_chapter", {}).values():
        for sentence in chapter_mentions:
            s = sentence.lower()
            if not s:
                continue

            place_near = person_near = False
            for m in mention_re.finditer(s):
                before, after = s[: m.start()], s[m.end():]
                place_window = _near_words(before, after)
                # The outer title of 'monsieur le duc de Bourgogne' names that person too.
                if person_of_re and person_of_re.search(before):
                    before = ""
                person_window = _near_words(before, after)
                place_near = place_near or bool(place_cues_re and place_cues_re.search(place_window))
                person_near = person_near or bool(person_cues_re and person_cues_re.search(person_window))
            if place_near:
                place_score += 2
            if person_near:
                person_score += 2

            if place_preps and re.search(rf"\b({place_preps})\s+{re.escape(mention_l)}\b", s):
                place_score += 1
            person_titles = "|".join(
                re.escape(t) for t in sorted(cue_words["person_cue_words"], key=len, reverse=True)
            )
            if person_titles and re.search(rf"\b({person_titles})\s+{re.escape(mention_l)}\b", s):
                person_score += 2
            # Narrative verbs strongly associated with persons in prose.
            if verbs_after and re.search(rf"\b{re.escape(mention_l)}\s+({verbs_after})\b", s):
                person_score += 1
            # An inverted dialogue tag: 'reprenait la Gaultière' (STU-2353).
            if verbs_before and re.search(
                rf"(?<!\w)({verbs_before})\s+(?:(?:{determiners})\s+)?{re.escape(mention_l)}\b", s
            ):
                person_score += 1
            if person_preps and re.search(
                rf"(?<!\w)({person_preps})\s+(?:(?:{determiners})\s+)?{re.escape(mention_l)}\b", s
            ):
                person_score += 1
            if event_suffixes and re.search(
                rf"\b{re.escape(mention_l)}\s+"
                rf"({event_suffixes})\b",
                s,
            ):
                event_score += 2
                event_cue_hits += 1
            if possessives and re.search(rf"\b{re.escape(mention_l)}({possessives})\b", s):
                person_score += 1

    if current == "PERSON" and event_cue_hits >= 1 and event_score >= 2 and event_score > max(place_score, person_score):
        return "EVENT"
    if current in {"ORG", "PLACE"} and person_score >= 2 and person_score > max(place_score, event_score):
        return "PERSON"
    if current in {"ORG", "PLACE"} and person_score >= 1 and place_score == 0 and event_score == 0:
        return "PERSON"
    return current


def _truncate_span(span):
    """
    Truncate a spaCy span at the last token that looks like a proper noun.

    A token is "proper" if its text is title-cased (is_title) or its POS tag is
    PROPN. If no token is proper (degenerate case), return the full span.

    Returns a span (not text) so start_char/end_char stay available — mention
    offsets are persisted (STU-489).

    Examples:
      "Barcelone de ténèbres" → "Barcelone"
      "Victor Grandes me sourit" → "Victor Grandes"
      "Victor Hugo" → "Victor Hugo" (unchanged)
      "Cotton-tail, who" → "Cotton-tail" (hyphen-attached suffix kept)
      "Queen Riadne's" → "Queen Riadne" (possessive dropped)
    """
    tokens = list(span)
    last_proper = 0  # fallback: 0 → return the full span if none is proper
    for i in range(len(tokens) - 1, -1, -1):
        if tokens[i].is_title or tokens[i].pos_ == "PROPN":
            last_proper = i + 1
            break
    if last_proper == 0:
        return span
    # A token glued to the one just kept (no whitespace between them, e.g. a
    # hyphen compound) is part of the same name even if it's lowercase and
    # tagged as a common noun — only a real, space-separated word is a
    # genuine trailing word to drop. A possessive clitic is glued too, but is
    # no part of the name (STU-2301).
    while (
        last_proper < len(tokens)
        and not tokens[last_proper - 1].whitespace_
        and tokens[last_proper].tag_ != "POS"
    ):
        last_proper += 1
    return span.doc[span.start : span.start + last_proper]


def _truncate_mention(span) -> str:
    return _truncate_span(span).text


def _extend_leading_honorific(span, cue_words: dict[str, frozenset[str]] | None):
    """
    Extend a PERSON span left by one token when it is immediately preceded by
    an honorific/title cue word (STU-777): spaCy's PERSON boundary sometimes
    excludes a leading "Mrs."/"Mr." even though the token is itself
    title-cased/PROPN — "old Mrs. Rabbit" extracts as bare "Rabbit". Mirrors
    `_truncate_span`'s trailing-side repair, applied to the leading side
    before the mention string is finalized.

    Only extends onto an adjacent token (no intervening punctuation) that is
    itself title-cased or PROPN — a lowercase cue word elsewhere in the
    sentence must not be swept in.
    """
    if span.label_ != "PERSON" or span.start == 0:
        return span
    person_cues = (cue_words or {}).get("person_cue_words")
    if not person_cues:
        return span
    prev = span.doc[span.start - 1]
    if not (prev.is_title or prev.pos_ == "PROPN"):
        return span
    if prev.text.rstrip(".").lower() not in person_cues:
        return span
    return Span(span.doc, prev.i, span.end, label=span.label_)


def _retype_demonym(span, cue_words: dict[str, frozenset[str]] | None):
    """
    Retype a capitalized demonym ("les Prussiens", "l'Allemand") as a one-token
    FACTION span (STU-787). fr_core_news has no NORP label: it types demonyms
    LOC or MISC, so without this a French book on a stock model can never
    produce a FACTION. A leading determiner is dropped from the span.

    A PERSON span is left alone: a demonym can also be a surname ("Normand").
    """
    demonyms = (cue_words or {}).get("demonyms")
    if not demonyms or LABEL_TO_TYPE.get(span.label_) == "PERSON":
        return span
    tokens = [t for t in span if t.pos_ != "DET"]
    if len(tokens) != 1 or not tokens[0].is_title or tokens[0].lower_ not in demonyms:
        return span
    return Span(span.doc, tokens[0].i, tokens[0].i + 1, label="FACTION")


def _reads_plural(span) -> bool:
    """
    True when *span* is a plural noun or the subject of a plural verb ("the
    Parshendi were"): the grammar treats it as many people (STU-2254).
    """
    root = span.root
    if "Plur" in root.morph.get("Number"):
        return True
    if root.dep_ not in ("nsubj", "nsubjpass"):
        return False
    verb = root.head
    auxes = [t for t in verb.children if t.dep_ in ("aux", "auxpass")]
    return any(t.tag_ == "VBP" or t.lower_ == "were" for t in (verb, *auxes))


def _is_group(entity: dict, key: str, cue_words: dict[str, frozenset[str]] | None) -> bool:
    """
    Whether a FACTION entity names a group (STU-2254). A word naming people
    but no group ("People", "the Twins") never does. spaCy's NORP on an
    invented word is a guess from its shape (Stormlight, Vorin), so a
    NORP-sourced entity must read as plural more than once: one plural
    reading can be a parser slip.
    """
    if key in (cue_words or {}).get("non_group_person_nouns", ()):
        return False
    return not entity["norp"] or entity["plural_mentions"] >= 2


def _follows_surname_title(span, cue_words: dict[str, frozenset[str]] | None) -> bool:
    """
    True when *span* directly follows a title that only takes a surname
    ("comtesse", "Mme"), optionally through a name particle: "la comtesse de
    Bréville" (STU-780). The span alone is a bare surname that is also a real
    commune, so spaCy types it LOC; the title is the only evidence it is a name.
    """
    titles = (cue_words or {}).get("surname_titles")
    if not titles or span.start == 0:
        return False
    i = span.start - 1
    if span.doc[i].lower_.replace("’", "'") in cue_words.get("name_connectors", ()) and i > 0:
        i -= 1
    return span.doc[i].lower_.rstrip(".") in titles


def _reads_person(span, cue_words: dict[str, frozenset[str]] | None) -> bool:
    """
    True when one mention says its name is a person's (STU-2319): a surname
    title precedes it (STU-780), a preposition only a person takes does ("chez
    Petra Cotes"), or the model labeled it one outside a place preposition. On
    a name it never saw, fr_core_news_lg labels "arrivée à Stapi" PER; "de"
    also joins a name ("le frère de Visitacion"), so it does not count as one.
    """
    if _follows_surname_title(span, cue_words):
        return True
    cue_words = cue_words or {}
    prev = span.doc[span.start - 1].lower_ if span.start > 0 else ""
    if prev in cue_words.get("person_prepositions", ()):
        return True
    return LABEL_TO_TYPE.get(span.label_) == "PERSON" and not _follows_place_preposition(span, cue_words)


def _follows_place_preposition(span, cue_words: dict[str, frozenset[str]] | None) -> bool:
    """True after a preposition that does not also join a name: "arrived at Bistritz", not "de"."""
    cue_words = cue_words or {}
    prev = span.doc[span.start - 1].lower_ if span.start > 0 else ""
    return prev in cue_words.get("place_prepositions", frozenset()) - cue_words.get("name_connectors", frozenset())


def _names_business_owner(span, cue_words: dict[str, frozenset[str]] | None) -> bool:
    """
    True for "l'établissement de Catarino" (STU-2323): a business names its owner
    or its town alike, so the mention reads as neither a person nor a place.
    """
    cue_words = cue_words or {}
    if span.start < 2:
        return False
    doc = span.doc
    return (
        doc[span.start - 1].lower_ in cue_words.get("name_connectors", ())
        and doc[span.start - 2].lower_ in cue_words.get("business_nouns", ())
    )


def _reads_place(span, cue_words: dict[str, frozenset[str]] | None) -> bool:
    """True after a place preposition or a determiner: "à Macondo", "du Scartaris" (STU-2326)."""
    cue_words = cue_words or {}
    prev = span.doc[span.start - 1].lower_ if span.start > 0 else ""
    return prev in cue_words.get("place_prepositions", frozenset()) | cue_words.get("determiners", frozenset())


def _is_person_epithet(entity: dict, registry: dict) -> bool:
    """
    True for a hyphenated name ending in a lowercase word whose first part names
    a person of the book: "Remedios-la-belle" (STU-2319). A hyphenated place
    name capitalizes its last part ("Boulogne-sur-Mer").
    """
    head, _, tail = entity["raw_mentions"][0].partition("-")
    if not tail or not tail.rsplit("-", 1)[-1].islower():
        return False
    return registry.get(head.lower(), {}).get("type") == "PERSON"


# Hardcoded chapters for --test mode (English, uses en_core_web_sm)
TEST_CHAPTERS = [
    {
        "id": "ch01",
        "title": "Chapter 1",
        "content": (
            "David Martin was a young writer who lived in Barcelona. "
            "He worked for a publisher named Vidal. "
            "The city of Barcelona was his home."
        ),
    },
    {
        "id": "ch02",
        "title": "Chapter 2",
        "content": (
            "David was walking through the old quarter when he met Pedro Vidal again. "
            "Barcelona was beautiful that evening. "
            "Martin stopped in front of the cathedral."
        ),
    },
    {
        "id": "ch03",
        "title": "Chapter 3",
        "content": (
            "The Vidal house was located on the main boulevard. "
            "David Martin knocked on the door. "
            "The Raval publishing house had closed its doors."
        ),
    },
]


def extract_context(doc, span) -> str:
    """
    Extract ~2-3 sentences of context around the entity span.
    Returns the sentence containing the entity plus one sentence on each side.
    """
    sentences = list(doc.sents)
    if not sentences:
        return span.text

    span_sent_start = span.sent.start
    try:
        sent_idx = next(
            i for i, s in enumerate(sentences) if s.start == span_sent_start
        )
    except StopIteration:
        return span.sent.text

    start = max(0, sent_idx - 1)
    end = min(len(sentences), sent_idx + 2)
    return " ".join(s.text.strip() for s in sentences[start:end])


def extract_entities(
    chapters: list[dict],
    nlp,
    cue_words: dict[str, frozenset[str]] | None = None,
    retag_from_context: bool = True,
    place_names: frozenset[str] = frozenset(),
) -> dict:
    """
    Process all chapters in order and build the entity registry.

    Returns:
      {"entities": {entity_id: {type, raw_mentions, first_seen,
                                mentions_by_chapter, mention_spans_by_chapter}}}

    Grouped by normalized mention text (lowercase + stripped).
    Same surface form in multiple chapters → one entry, multiple chapter keys.
    Alias resolution is left to the LLM stage.

    mention_spans_by_chapter (STU-489) records EVERY occurrence as
    {surface, start, end} — character offsets into the chapter content
    (the same text saved to chapters.json), so downstream consumers can
    extract a window centered on the mention. Unlike mentions_by_chapter
    (contexts, capped at 3 per chapter), it is not capped: offsets are cheap.
    Contexts pair with the first spans of a chapter (both appended in
    occurrence order).
    """
    registry: dict[str, dict] = {}
    misc: dict[str, dict] = {}
    entity_counter = 0

    for chapter in chapters:
        if "content" not in chapter or "id" not in chapter:
            raise ValueError(f"chapter missing required fields 'content' or 'id': {list(chapter.keys())}")
        if is_frontmatter_chapter(chapter):
            continue
        chapter_id = chapter["id"]
        doc = nlp(chapter["content"])
        for ent in doc.ents:
            ent = _retype_demonym(ent, cue_words)
            is_misc = ent.label_ == "MISC"
            if not is_misc and ent.label_ not in KEPT_LABELS:
                continue

            ent = _extend_leading_honorific(ent, cue_words)
            mention_span = _truncate_span(ent)
            mention_text = mention_span.text
            key = mention_text.lower().strip()
            if not key:
                continue
            if not _is_valid_mention(mention_text):
                continue
            if not _is_valid_span(ent):          # ← new line
                continue
            if is_misc and len(mention_span) > 1:
                continue

            context = extract_context(doc, ent)

            target = misc if is_misc else registry
            if key not in target:
                if not is_misc:
                    entity_counter += 1
                target[key] = {
                    "id": f"entity_{entity_counter:03d}",
                    "type": "PERSON" if is_misc else LABEL_TO_TYPE.get(ent.label_, "OTHER"),
                    "raw_mentions": [mention_text],
                    "first_seen": chapter_id,
                    "mentions_by_chapter": {},
                    "mention_spans_by_chapter": {},
                    "mention_count": 1,
                    "person_mentions": 0,
                    "business_mentions": 0,
                    "place_mentions": 0,
                    "norp": ent.label_ == "NORP",
                    "plural_mentions": 0,
                }
            else:
                if mention_text not in target[key]["raw_mentions"]:
                    target[key]["raw_mentions"].append(mention_text)
                target[key]["mention_count"] += 1

            if target[key]["type"] == "PLACE" and _names_business_owner(ent, cue_words):
                target[key]["business_mentions"] += 1
            elif target[key]["type"] == "PLACE" and _reads_person(ent, cue_words):
                target[key]["person_mentions"] += 1
            if target[key]["type"] == "PLACE" and _reads_place(ent, cue_words):
                target[key]["place_mentions"] += 1
            elif target[key]["type"] == "PERSON" and _follows_place_preposition(ent, cue_words):
                target[key]["place_mentions"] += 1
            if is_misc and _reads_person(ent, cue_words):
                target[key]["person_mentions"] += 1
            if target[key]["norp"] and _reads_plural(ent):
                target[key]["plural_mentions"] += 1

            target[key]["mentions_by_chapter"].setdefault(chapter_id, [])
            if len(target[key]["mentions_by_chapter"][chapter_id]) < 3:
                target[key]["mentions_by_chapter"][chapter_id].append(context)
            target[key]["mention_spans_by_chapter"].setdefault(chapter_id, []).append(
                {
                    "surface": mention_text,
                    "start": mention_span.start_char,
                    "end": mention_span.end_char,
                }
            )

    for v in registry.values():
        # Typed by its first mention, a name keeps LOC unless at least half its
        # mentions read as a person's; one "comte de Paris" among many "Paris" does not.
        # A business mention abstains, so a name only ever given as one stays PLACE.
        voters = v["mention_count"] - v["business_mentions"]
        if v["type"] == "PLACE" and v["person_mentions"] and 2 * v["person_mentions"] >= voters:
            v["type"] = "PERSON"
        # The mirror reads only the preposition: the model labels Coppenole and Graüben
        # LOC more often than PER, and "dit à Graüben" is rare (STU-2348).
        elif v["type"] == "PERSON" and 2 * v["place_mentions"] >= v["mention_count"]:
            v["type"] = "PLACE"
    # A first name alone reads as a town to the model, the full name as a person
    # ("Amparo" / "Amparo Moscote"), unless the book ever writes it as a place
    # ("à Macondo"); a surname alone stays a place (STU-2326).
    first_names = {key.split()[0] for key, v in registry.items() if v["type"] == "PERSON" and " " in key}
    for key, v in registry.items():
        if v["type"] == "PLACE" and key in first_names and not v["place_mentions"]:
            v["type"] = "PERSON"
    # After the vote, so an epithet does not depend on whether its head was seen first.
    for v in registry.values():
        if v["type"] == "PLACE" and _is_person_epithet(v, registry):
            v["type"] = "PERSON"
    # fr_core_news_lg labels most bare surnames MISC ("Gringoire", "Phoebus"). Keep one
    # the book also names as a person: a full name's surname, or after a person-only
    # cue. "Olivier le Diable" does not make "Diable" a surname (STU-2340).
    connectors = (cue_words or {}).get("name_connectors", frozenset())
    surnames = {
        words[-1] for words in (key.split() for key, v in registry.items() if v["type"] == "PERSON")
        if len(words) > 1 and words[-2] not in connectors
    }
    for key, m in misc.items():
        named = key in surnames or m["person_mentions"]
        v = registry.get(key)
        if v is None and named:
            entity_counter += 1
            m["id"] = f"entity_{entity_counter:03d}"
            registry[key] = m
        elif v is not None and (v["type"] == "PERSON" or (named and m["mention_count"] > v["mention_count"])):
            v["type"] = "PERSON"
            _absorb_mentions(v, m, chapters)
    registry = {
        key: v for key, v in registry.items()
        if v["type"] != "FACTION" or _is_group(v, key, cue_words)
    }
    for v in registry.values():
        del v["norp"], v["plural_mentions"], v["person_mentions"], v["business_mentions"], v["place_mentions"]
    entities = {
        "entities": {
            v["id"]: {k: v[k] for k in v if k != "id"}
            for v in registry.values()
        }
    }
    if retag_from_context:
        for entity in entities["entities"].values():
            entity["type"] = _retag_entity_type_from_context(entity, cue_words=cue_words)
    for entity in entities["entities"].values():
        if entity["raw_mentions"][0].lower().strip() in place_names:
            entity["type"] = "PLACE"
    _attribute_bare_ranks(entities["entities"], chapters, cue_words)
    return entities


def _absorb_mentions(entity: dict, other: dict, chapters: list[dict]) -> None:
    """
    Fold *other*'s mentions into *entity*. Its spans go after the entity's own in
    each chapter, and its contexts only fill free slots, so contexts stay paired
    with the first spans of a chapter.
    """
    for mention in other["raw_mentions"]:
        if mention not in entity["raw_mentions"]:
            entity["raw_mentions"].append(mention)
    entity["mention_count"] += other["mention_count"]
    for chapter_id, spans in other["mention_spans_by_chapter"].items():
        entity["mention_spans_by_chapter"].setdefault(chapter_id, []).extend(spans)
        contexts = entity["mentions_by_chapter"].setdefault(chapter_id, [])
        contexts.extend(other["mentions_by_chapter"][chapter_id][: 3 - len(contexts)])
    order = {c["id"]: i for i, c in enumerate(chapters)}
    for field in ("mentions_by_chapter", "mention_spans_by_chapter"):
        entity[field] = dict(sorted(entity[field].items(), key=lambda kv: order[kv[0]]))
    entity["first_seen"] = next(iter(entity["mention_spans_by_chapter"]))


def _paragraph_of(text: str, offset: int) -> int:
    return text.count("\n\n", 0, offset)


def _attribute_bare_ranks(
    entities: dict, chapters: list[dict], cue_words: dict[str, frozenset[str]] | None
) -> None:
    """Hand each mention of a bare rank ("King", "the Princess") to the one named
    holder of that rank in its paragraph, or else in the nearest preceding
    paragraph of its chapter naming one (STU-2295). The bare word stands for
    whichever ruler the scene is about, so it is never one character.

    Two holders there: the mention is dropped, a missed attribution being better
    than a wrong one (STU-538). No holder named before it in the chapter: it stays,
    since the rank then names someone the book never names (the Mangaboo Princess).
    """
    ranks = fold_vocabulary((cue_words or {}).get("ranks", ()))
    if not ranks:
        return
    determiners = (cue_words or {}).get("determiners", ())
    persons = {eid: e for eid, e in entities.items() if e["type"] == "PERSON"}
    bare: dict[str, str] = {}
    holders: dict[str, set[str]] = {}
    for eid, entity in persons.items():
        tokens = canonical_tokens(entity["raw_mentions"][0], determiners)
        if len(tokens) == 1 and tokens[0] in ranks:
            bare[eid] = tokens[0]
            continue
        surface_tokens = {t for raw in entity["raw_mentions"] for t in fold_tokens(raw)}
        for rank in surface_tokens & ranks:
            holders.setdefault(rank, set()).add(eid)
    texts = {c["id"]: c["content"] for c in chapters if "id" in c and "content" in c}
    # Read before any span moves, so a mention handed to a holder never widens its reach.
    named_in: dict[tuple[str, str], dict[int, set[str]]] = {}
    for rank, rank_holders in holders.items():
        for hid in rank_holders:
            for chapter_id, spans in persons[hid]["mention_spans_by_chapter"].items():
                by_paragraph = named_in.setdefault((rank, chapter_id), {})
                for span in spans:
                    by_paragraph.setdefault(
                        _paragraph_of(texts.get(chapter_id, ""), span["start"]), set()
                    ).add(hid)

    for eid, rank in bare.items():
        entity = entities[eid]
        dropped = 0
        for chapter_id, spans in list(entity["mention_spans_by_chapter"].items()):
            by_paragraph = named_in.get((rank, chapter_id), {})
            contexts = entity["mentions_by_chapter"].get(chapter_id, [])
            kept, kept_contexts = [], []
            for i, span in enumerate(spans):
                paragraph = _paragraph_of(texts.get(chapter_id, ""), span["start"])
                before = [p for p in by_paragraph if p <= paragraph]
                if not before:
                    kept.append(span)
                    if i < len(contexts):
                        kept_contexts.append(contexts[i])
                    continue
                in_scope = by_paragraph[max(before)]
                if len(in_scope) == 1:
                    holder = persons[next(iter(in_scope))]
                    holder["mention_spans_by_chapter"].setdefault(chapter_id, []).append(span)
                    holder["mention_count"] += 1
                else:
                    dropped += 1
                entity["mention_count"] -= 1
            if kept:
                entity["mention_spans_by_chapter"][chapter_id] = kept
                entity["mentions_by_chapter"][chapter_id] = kept_contexts
            else:
                del entity["mention_spans_by_chapter"][chapter_id]
                entity["mentions_by_chapter"].pop(chapter_id, None)
        log_drop(
            "entity-extraction.bare_rank",
            entity["raw_mentions"][0],
            dropped,
            "two named holders of the rank in scope",
        )
        if not entity["mention_spans_by_chapter"]:
            del entities[eid]


def split_entities(entities: dict) -> tuple[dict, dict]:
    """
    Split the full entity registry into two structures:
    - entities_for_resolution: lightweight (type, raw_mentions, first_seen, mention_count)
    - entities_full: complete (includes mentions_by_chapter, mention_spans_by_chapter)

    Returns (entities_for_resolution, entities_full).
    """
    _FULL_ONLY = {"mentions_by_chapter", "mention_spans_by_chapter"}
    entities_for_resolution = {
        entity_id: {k: v for k, v in entity.items() if k not in _FULL_ONLY}
        for entity_id, entity in entities.items()
    }
    return entities_for_resolution, entities


def split_by_type(entities_full: dict) -> dict[str, dict]:
    """
    Partition entities_full by entity type.

    Returns a dict keyed by each NER type (entity_taxonomy.ner_types()).
    Entities of any other type (e.g. "OTHER") are silently dropped.
    """
    result: dict[str, dict] = {t: {} for t in ner_types()}
    for entity_id, entity in entities_full.items():
        t = entity.get("type", "OTHER")
        if t in result:
            result[t][entity_id] = entity
    return result


def run_test_mode() -> None:
    """
    Standalone test mode: run entity extraction on hardcoded chapters.
    Prints entity count by type and a sample of 3 entities.
    Does not read stdin or write persons_full.json, places_full.json, or orgs_full.json.
    """
    import spacy

    print("Loading en_core_web_sm...", file=sys.stderr)
    nlp, _ = _load_spacy_model_with_fallback(spacy.load, "en_core_web_sm")

    print("Extracting entities from 3 hardcoded chapters...", file=sys.stderr)
    try:
        result = extract_entities(TEST_CHAPTERS, nlp)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    entities = result["entities"]
    entities_for_resolution, _ = split_entities(entities)

    type_counts: dict[str, int] = {}
    for entity in entities.values():
        t = entity["type"]
        type_counts[t] = type_counts.get(t, 0) + 1

    print(f"\n=== Test Mode Results ===")
    print(f"Total entities extracted: {len(entities)}")
    for t, count in sorted(type_counts.items()):
        print(f"  {t}: {count}")

    print(f"\nSample (first 3 entities in entities_for_resolution):")
    for entity_id, entity in list(entities_for_resolution.items())[:3]:
        print(
            f"  [{entity_id}] mentions={entity['raw_mentions']} "
            f"type={entity['type']} first_seen={entity['first_seen']}"
        )

    full_size = len(json.dumps(entities, ensure_ascii=False))
    slim_size = len(json.dumps(entities_for_resolution, ensure_ascii=False))
    print(
        f"\nSize: entities_full={full_size} chars, entities_for_resolution={slim_size} chars "
        f"({100 * slim_size // full_size if full_size else 0}% of full)"
    )

    by_type = split_by_type(entities)
    print("\nPer-type file sizes (chars):")
    for type_key, filename, json_key in full_registry_files():
        size = len(json.dumps({json_key: by_type[type_key]}, ensure_ascii=False))
        print(f"  {filename}: {size} chars ({len(by_type[type_key])} entities)")


def save_chapters_json(chapters: list[dict], path: str = "chapters.json") -> None:
    """Save raw chapter text to chapters.json for downstream coref stage."""
    data = {"chapters": {ch["id"]: ch["content"] for ch in chapters}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


EXTRACTION_CACHE_FILE = "extraction_cache.json"

# The code and word lists that decide what extraction emits, beyond the book's own input.
EXTRACTOR_SOURCES = (
    Path(__file__).resolve(),
    *sorted((PROJECT_ROOT / "wiki_creator" / "nlp").glob("*.py")),
    *sorted(CUE_WORDS_DIR.glob("*.json")),
)


def _extractor_version() -> str:
    """Hash of the extractor itself (STU-2020): its source, the cue-word packs and the
    label-to-type mappings from base.yaml, so an extraction fix misses a warm cache
    without anyone remembering to bump a constant."""
    h = hashlib.sha256()
    h.update(json.dumps([ner_label_map(), gliner_label_map()], sort_keys=True).encode("utf-8"))
    for path in EXTRACTOR_SOURCES:
        h.update(path.read_bytes())
    return h.hexdigest()


def _extraction_cache_key(chapters: list[dict], input_data: dict) -> str:
    """Key extraction on exactly what the stage consumes (STU-631).

    The chapters payload already carries the EPUB content, the WIKI_MAX_CHAPTERS
    truncation and the section-filter front-matter tags; the fingerprint carries
    the resolved `ner` block (STU-560); the extractor version carries the code
    and type mapping (STU-2020). So a re-imported EPUB, a chapter-cap change, a
    `ner.invented_names` flip or an extraction fix all move the key by
    construction — the exact case STU-457's completion-flag skip got wrong.
    """
    material = json.dumps(
        {
            "chapters": chapters,
            "fingerprint": extraction_fingerprint(input_data),
            "extractor": _extractor_version(),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _load_extraction_cache(processing: Path, key: str) -> dict | None:
    """Return the cached `entities_for_resolution` iff every artifact a full run
    would have written is present and the stored key matches — a partial or
    cleaned processing dir is a miss, so `expected_outputs` (STU-600) never sees
    a hit standing on absent files."""
    cache_path = processing / EXTRACTION_CACHE_FILE
    if not cache_path.exists():
        return None
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if cached.get("key") != key:
        return None
    required = [processing / EXTRACTION_CONFIG_FILE, processing / "chapters.json"]
    required += [processing / filename for _, filename, _ in full_registry_files()]
    if not all(p.exists() for p in required):
        return None
    return cached.get("entities_for_resolution")


def main() -> None:
    if "--test" in sys.argv:
        run_test_mode()
        return

    payload = studio_io.read_payload()

    input_data = yaml.safe_load(payload.get("additional_context", "")) or {}
    prev_outputs = payload.get("previous_outputs", {})
    # section-filter re-emits epub-parse's payload with front matter tagged; read
    # it by name, never positionally — insertion order would hand back epub-parse's
    # untagged chapters if context.include ever gained a stage. Falls back to
    # epub-parse for runs/tests without the section-filter stage.
    epub_output = (
        prev_outputs.get("section-filter")
        or prev_outputs.get("epub-parse")
        or {}
    )
    chapters = epub_output.get("chapters", [])
    spacy_model = input_data.get("spacy_model", "en_core_web_sm")

    if not chapters:
        json.dump({"error": "missing field: chapters"}, sys.stdout)
        sys.exit(1)

    paths = studio_io.paths_from_payload(payload, strict=False)
    cache_key = _extraction_cache_key(chapters, input_data)
    if paths is not None:
        cached = _load_extraction_cache(paths.processing, cache_key)
        if cached is not None:
            print("[extraction] cache hit — skipping spaCy/GLiNER pass (STU-631)", file=sys.stderr)
            json.dump({"entities_for_resolution": cached}, sys.stdout, ensure_ascii=False)
            return

    # Resolves the book language explicit-or-fail: a non-inferable model (local
    # path, community model) without an explicit `language:` raises here (STU-453).
    book_lang = _book_language(input_data)

    import spacy
    try:
        nlp, loaded_model = _load_spacy_model_with_fallback(spacy.load, spacy_model, book_lang)
    except OSError as e:
        json.dump({"error": str(e)}, sys.stdout, ensure_ascii=False)
        sys.exit(1)
    if loaded_model != spacy_model:
        print(f"[WARN] spaCy model '{spacy_model}' not available; using '{loaded_model}'", file=sys.stderr)
    _ensure_sentencizer(nlp)

    # GLiNER takes over the `ner` slot, so every audit below still introspects
    # whatever will actually produce the entities (STU-521).
    ner = _ner_config(input_data)
    if ner.invented_names:
        from wiki_creator.nlp.gliner_ner import attach as _attach_gliner

        _attach_gliner(nlp, gliner_label_map(), model=ner.model, threshold=ner.threshold)

    # Per-book gazetteer for characters named by a common noun, after the NER
    # slot so it can add what the model missed (STU-630).
    from wiki_creator.nlp.gazetteer import attach as _attach_gazetteer

    _attach_gazetteer(nlp, list(ner.character_names))

    # Role-word seeding (STU-778): a book-declared role
    # (`classification.roles_naming_one_character`) that spaCy never tags,
    # because it is a common noun, not a proper name ("Father", "the Captain").
    # Matched case-insensitively so both "Father" and "father" are candidate
    # spans; `_is_valid_mention`'s uppercase-first-letter rule below still
    # decides which occurrences actually become a mention.
    classification_cfg = input_data.get("classification", {}) or {}
    role_seeds = list(classification_cfg.get("roles_naming_one_character", []))
    _attach_gazetteer(nlp, role_seeds, case_sensitive=False, pipe_name="role_seed_gazetteer")
    role_seed_keys = frozenset(
        word.strip().lower() for word in role_seeds if word and word.strip()
    )

    _log_pipeline(nlp, loaded_model)
    _audit_ner_labels(nlp)
    _warn_if_no_pos_tagger(nlp)

    try:
        cue_words_language = _resolve_cue_words_language(
            book_lang,
            input_data.get("cue_words_language", "auto"),
        )
        cue_words = _load_cue_words(cue_words_language)
        # The context retag repairs spaCy's typing of names it never memorised.
        # A prompt-typed model has no such gap and the repair only misfires on it
        # (STU-537).
        result = extract_entities(
            chapters,
            nlp,
            cue_words=cue_words,
            retag_from_context=not ner.invented_names,
            place_names=frozenset(name.lower().strip() for name in ner.place_names),
        )
    except ValueError as e:
        json.dump({"error": str(e)}, sys.stdout)
        sys.exit(1)

    min_mentions_absolute = _get_min_mentions_absolute(input_data)
    filtered_entities = filter_entities_by_min_mentions(
        result["entities"], min_mentions_absolute, role_seed_keys
    )
    entities_for_resolution, entities_full = split_entities(filtered_entities)

    if not entities_for_resolution:
        json.dump(
            {"error": "no entities extracted after min_mentions_absolute filter — verify spaCy model and input chapters"},
            sys.stdout,
        )
        sys.exit(1)

    # Write full entities to disk split by type, for wiki-generation to read via repo_manager-read_file
    if paths is None:
        paths = studio_io.paths_from_payload(payload)  # strict: a run producing entities must declare file_path
    paths.processing.mkdir(parents=True, exist_ok=True)
    by_type = split_by_type(entities_full)
    for type_key, filename, json_key in full_registry_files():
        records = {eid: EntityFull(**rec) for eid, rec in by_type[type_key].items()}
        payload = studio_io.to_dict(records)
        studio_io.from_dict(dict[str, EntityFull], payload)  # self-check: never write off-schema
        with open(paths.processing / filename, "w", encoding="utf-8") as f:
            json.dump({json_key: payload}, f, ensure_ascii=False)

    save_chapters_json(chapters, path=str(paths.processing / "chapters.json"))

    with open(paths.processing / EXTRACTION_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(extraction_fingerprint(input_data), f, ensure_ascii=False)

    with open(paths.processing / EXTRACTION_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump({"key": cache_key, "entities_for_resolution": entities_for_resolution}, f, ensure_ascii=False)

    # Output lightweight entities to stdout → becomes entity-resolution's previous_stage_output
    json.dump({"entities_for_resolution": entities_for_resolution}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
