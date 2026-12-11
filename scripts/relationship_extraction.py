#!/usr/bin/env python3
"""
Stage: Relationship Extraction (STU-229)
Builds a weighted co-occurrence graph between resolved PERSON entities.

Pipeline position:
  epub-parse → entity-extraction → entity-clustering → entity-resolution
  → relationship-extraction → wiki-generation

Input (via Studio context):
  previous_outputs.entity-resolution: { "entities": [{canonical_name, type, aliases, source_ids, relevant}] }
  Files read from repo root: persons_full.json, places_full.json, orgs_full.json

Output (stdout):
  {
    "relationships": [
      {
        "entity_a": "David Martín",
        "entity_b": "Pedro Vidal",
        "cooccurrence_count": 45,
        "chapters": ["ch01", "ch03"],
        "sample_contexts": ["Vidal tendit le manuscrit à Martín..."],
        "relationship_type": null,
        "direction": null,
        "evolution": null,
        "key_moments": []
      }
    ],
    "stats": {
      "total_pairs_checked": 120,
      "pairs_above_threshold": 18,
      "window_size": 5,
      "threshold": 5
    }
  }

Standalone test:
  python scripts/relationship_extraction.py --test
  python scripts/relationship_extraction.py --test --window 3 --threshold 2
  python scripts/relationship_extraction.py --test --coref
  python scripts/relationship_extraction.py --live --coref
  python scripts/relationship_extraction.py --live --coref --workers 4
  python scripts/relationship_extraction.py --test --coref --workers 2
  python scripts/relationship_extraction.py --test --coref --coref-max-chars 0

Workers / RAM budget (LingMessCoref ~590M params per worker):
  --workers 1  :  ~3 GB  (default, safe on any machine)
  --workers 2  :  ~5 GB
  --workers 4  :  ~10 GB (recommended on 16 GB machines)
  --workers 8  :  ~20 GB (recommended on 32 GB machines)
  If a worker runs out of memory, it returns [] for its chapter (graceful skip).
"""

import functools
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
from wiki_creator.paths import book_paths_from_yaml, BookPaths
from wiki_creator.lang import load_lang_config, infer_language
from wiki_creator.nlp.loader import load_spacy_model
from wiki_creator.page_templates import confidence_definitions, relationship_definitions
from wiki_creator.types import Relationship, RelationshipBundle
from wiki_creator import studio_io


DEFAULT_WINDOW = 5
DEFAULT_THRESHOLD = 5
DEFAULT_MIN_COOCCURRENCE = 3
DEFAULT_MIN_CHAPTERS_TOGETHER = 2
_MAX_DIRECT_INTERACTION_GAP = 1  # max sentence distance to qualify as direct interaction

_SENTENCIZER = None


def _sentencizer():
    """Rule-based sentence splitter — punctuation only, so no model, no language."""
    global _SENTENCIZER
    if _SENTENCIZER is None:
        import spacy

        nlp = spacy.blank("xx")
        nlp.add_pipe("sentencizer")
        nlp.max_length = 10_000_000
        _SENTENCIZER = nlp
    return _SENTENCIZER


@functools.lru_cache(maxsize=4)
def _sentence_spans(text: str) -> tuple[tuple[int, int, str], ...]:
    """(start_char, end_char, sentence) for each sentence of text, in order."""
    return tuple(
        (sent.start_char, sent.end_char, sent.text.strip())
        for sent in _sentencizer()(text).sents
        if sent.text.strip()
    )


def split_sentences(text: str) -> list[str]:
    """The sentences of text, in order.

    The stage speaks one splitter: coref attributes pronoun sentences by their
    text, and the window looks those strings up.
    """
    return [sentence for _, _, sentence in _sentence_spans(text)]


def _tightest_span(window: list[str], name_a: str, name_b: str) -> str | None:
    """Return the minimal sentence span around the closest co-occurrence of name_a
    and name_b, if they appear within _MAX_DIRECT_INTERACTION_GAP sentences of each other.

    Returns None if either name is absent from the window, or if the closest pair
    is farther apart than _MAX_DIRECT_INTERACTION_GAP — indicating co-presence without
    direct interaction.
    """
    # Match names not preceded by "of " (artifact genitives like "Eye of Elena" are excluded)
    pat_a = re.compile(r'(?<!of )' + r'\b' + re.escape(name_a.lower()) + r'\b')
    pat_b = re.compile(r'(?<!of )' + r'\b' + re.escape(name_b.lower()) + r'\b')

    indices_a = [i for i, s in enumerate(window) if pat_a.search(s.lower())]
    indices_b = [i for i, s in enumerate(window) if pat_b.search(s.lower())]

    if not indices_a or not indices_b:
        return None

    best_gap: int | None = None
    best_lo, best_hi = 0, 0
    for ia in indices_a:
        for ib in indices_b:
            gap = abs(ia - ib)
            if best_gap is None or gap < best_gap:
                best_gap = gap
                best_lo = min(ia, ib)
                best_hi = max(ia, ib)

    if best_gap > _MAX_DIRECT_INTERACTION_GAP:
        return None

    return " ".join(window[best_lo : best_hi + 1])


_NEGATION_RELATION_RE = re.compile(
    r"\bit wasn't with\b|\bit was not with\b|\bnothing to do with\b"
    r"|\bnot involved with\b|\bwasn't involved with\b|\bhad no connection\b",
    re.IGNORECASE,
)


def _is_negating_relationship(span: str) -> bool:
    """Return True if span explicitly negates a direct relationship between co-present names."""
    return bool(_NEGATION_RELATION_RE.search(span))


def _span_contains_both(span: str, name_a: str, name_b: str) -> bool:
    """Return True if both name forms appear (word-boundary) in the span."""
    span_lower = span.lower()
    return (
        bool(re.search(r'\b' + re.escape(name_a.lower()) + r'\b', span_lower))
        and bool(re.search(r'\b' + re.escape(name_b.lower()) + r'\b', span_lower))
    )


def build_cooccurrence_graph(
    entities: list[dict],
    chapters: dict[str, str],
    window_size: int = DEFAULT_WINDOW,
    threshold: int = DEFAULT_THRESHOLD,
    min_cooccurrence: int | None = None,
    min_chapters_together: int = DEFAULT_MIN_CHAPTERS_TOGETHER,
    mentions_by_entity: dict[str, dict[str, list[str]]] | None = None,
) -> tuple[list[dict], dict]:
    """
    Build weighted co-occurrence graph between PERSON entities.

    Args:
        entities: resolved entities with canonical_name, aliases, relevant, type
        chapters: {chapter_id: full_text} from chapters.json — the window slides
            over each chapter's own sentences, in the chapter's order, so
            "N sentences apart" means N sentences apart in the book (STU-536).
        window_size: sliding window of N sentences
        threshold: minimum co-occurrence count to include in output
        min_cooccurrence: minimum co-occurrence count to include. Overrides threshold
            when provided. Defaults to None (falls back to threshold).
        min_chapters_together: minimum number of distinct chapters the pair must
            co-occur in. Defaults to DEFAULT_MIN_CHAPTERS_TOGETHER (2).
        mentions_by_entity: {canonical_name: {chapter_id: [sentence, ...]}} —
            presence the name regex cannot see, i.e. the pronoun sentences coref
            attributes to an entity. A sentence listed here counts the entity as
            present, but carries no name to quote, so it never yields a context.

    Returns:
        (relationships list, stats dict)
    """
    effective_min_cooc = min_cooccurrence if min_cooccurrence is not None else threshold

    # Filter to PERSON entities that are relevant
    persons = [e for e in entities if e.get("type") == "PERSON" and e.get("relevant", True)]

    # Build lookup: all known names (canonical + aliases ≥4 chars) → canonical_name
    name_to_canonical: dict[str, str] = {}
    for entity in persons:
        canonical = entity["canonical_name"]
        key = canonical.lower()
        if key in name_to_canonical and name_to_canonical[key] != canonical:
            print(f"[WARN] Name collision: '{canonical}' conflicts with '{name_to_canonical[key]}'", file=sys.stderr)
        name_to_canonical[key] = canonical
        for alias in entity.get("aliases", []):
            if len(alias) >= 4:
                alias_key = alias.lower()
                if alias_key in name_to_canonical and name_to_canonical[alias_key] != canonical:
                    print(f"[WARN] Alias collision: '{alias}' maps to both '{name_to_canonical[alias_key]}' and '{canonical}'", file=sys.stderr)
                else:
                    name_to_canonical[alias_key] = canonical

    # Reverse lookup: canonical name → all name forms (original case preserved)
    _canonical_to_names: dict[str, list[str]] = {}
    for entity in persons:
        canonical = entity["canonical_name"]
        _canonical_to_names.setdefault(canonical, []).append(canonical)
        for alias in entity.get("aliases", []):
            if len(alias) >= 4:
                _canonical_to_names.setdefault(canonical, []).append(alias)

    # Canonical form first, so it wins over an alias when both are in a sentence.
    name_patterns = [
        (re.compile(r'\b' + re.escape(name.lower()) + r'\b'), name, canonical)
        for canonical, names in _canonical_to_names.items()
        for name in names
        if name_to_canonical.get(name.lower()) == canonical
    ]

    # Co-occurrence matrix: {(canonical_a, canonical_b): {"count": int, "chapters": set, "contexts": list}}
    cooc: dict[tuple[str, str], dict] = {}

    total_pairs_checked = len(persons) * (len(persons) - 1) // 2

    persons_canonical = {e["canonical_name"] for e in persons}

    # Sentences coref attributed to an entity through a pronoun: {chapter: {sentence: {canonical}}}
    attributed: dict[str, dict[str, set[str]]] = {}
    for canonical, by_chapter in (mentions_by_entity or {}).items():
        if canonical not in persons_canonical:
            continue
        for chapter_id, sentences in by_chapter.items():
            for sentence in sentences:
                attributed.setdefault(chapter_id, {}).setdefault(sentence, set()).add(canonical)

    # Slide window once per chapter
    for chapter_id, text in chapters.items():
        sentences = split_sentences(text)

        # Which entities each sentence names, resolved once: every sentence is
        # read by up to window_size windows.
        names_by_sentence: list[dict[str, str]] = []
        for sentence in sentences:
            sentence_lower = sentence.lower()
            found: dict[str, str] = {}
            for pattern, name, canonical in name_patterns:
                if canonical not in found and pattern.search(sentence_lower):
                    found[canonical] = name
            for canonical in attributed.get(chapter_id, {}).get(sentence, ()):
                found.setdefault(canonical, canonical)
            names_by_sentence.append(found)

        for i in range(len(sentences)):
            window = sentences[i : i + window_size]
            window_names = names_by_sentence[i : i + window_size]

            present: dict[str, str] = {}
            for found in window_names:
                for canonical, name in found.items():
                    present.setdefault(canonical, name)

            # Record all pairs in this window
            present_list = sorted(present)
            for idx_a in range(len(present_list)):
                for idx_b in range(idx_a + 1, len(present_list)):
                    a, b = present_list[idx_a], present_list[idx_b]
                    key = (a, b)
                    if key not in cooc:
                        cooc[key] = {"count": 0, "chapters": set(), "contexts": [], "context_chapters": set()}
                    cooc[key]["count"] += 1
                    cooc[key]["chapters"].add(chapter_id)
                    name_a_in_window = present[a]
                    name_b_in_window = present[b]
                    span = _tightest_span(window, name_a_in_window, name_b_in_window)
                    if (span is not None
                            and _span_contains_both(span, name_a_in_window, name_b_in_window)
                            and not _is_negating_relationship(span)
                            and chapter_id not in cooc[key]["context_chapters"]):
                        # gap=0 means both names appear in the same sentence — stronger signal
                        # of direct interaction than gap=1 (adjacent sentences).
                        same_sentence = any(a in found and b in found for found in window_names)
                        gap = 0 if same_sentence else 1
                        cooc[key]["contexts"].append((span, gap))
                        cooc[key]["context_chapters"].add(chapter_id)

    def _pick_distributed(items: list[str], n: int) -> list[str]:
        """Pick up to n items evenly spaced across the list."""
        if len(items) <= n:
            return items
        step = len(items) / n
        return [items[int(i * step)] for i in range(n)]

    def _sample_distributed(contexts: list[tuple[str, int]], n: int = 12) -> list[str]:
        """Pick up to n contexts, preferring gap=0 (same-sentence) over gap=1 (adjacent)."""
        gap0 = [span for span, gap in contexts if gap == 0]
        gap1 = [span for span, gap in contexts if gap == 1]
        selected = _pick_distributed(gap0, n)
        remaining = n - len(selected)
        if remaining > 0:
            selected += _pick_distributed(gap1, remaining)
        return selected

    # Build output: filter by min_cooccurrence and min_chapters_together
    relationships = []
    for (a, b), data in cooc.items():
        if (data["count"] >= effective_min_cooc
                and len(data["chapters"]) >= min_chapters_together
                and len(data["contexts"]) > 0):
            relationships.append({
                "entity_a": a,
                "entity_b": b,
                "cooccurrence_count": data["count"],
                "chapters": sorted(data["chapters"]),
                "sample_contexts": _sample_distributed(data["contexts"]),
                "relationship_type": None,
                "direction": None,
                "evolution": None,
                "key_moments": [],
            })

    relationships.sort(key=lambda r: r["cooccurrence_count"], reverse=True)

    pairs_above = len(relationships)
    stats = {
        "total_pairs_checked": total_pairs_checked,
        "pairs_above_threshold": pairs_above,
        "window_size": window_size,
        "threshold": effective_min_cooc,
        "min_cooccurrence": effective_min_cooc,
        "min_chapters_together": min_chapters_together,
    }

    return relationships, stats


def enrich_mentions_with_coref(
    chapters: dict[str, str],
    entities: list[dict],
    mentions_by_entity: dict[str, dict[str, list[str]]],
    silence_window: int = 5,
    nlp=None,
    pronouns=None,
) -> dict[str, dict[str, list[str]]]:
    """
    Enrich mentions_by_entity with pronoun sentences via a spaCy-only heuristic.

    For each chapter, process sentences with fr_core_news_lg. Track the last known
    PERSON canonical entity ("active entity"). When a sentence has French pronouns
    but no PERSON entity, add it to the active entity's mentions. Reset the active
    entity after `silence_window` consecutive sentences with no PERSON mention.

    Args:
        chapters: {chapter_id: full_text} from chapters.json
        entities: resolved entities list (canonical_name, aliases, type, relevant)
        mentions_by_entity: existing {canonical → {chapter_id → [sentences]}}
        silence_window: reset active entity after this many sentences with no PERSON
        nlp: optional pre-loaded spaCy model; if None, loads fr_core_news_lg
        pronouns: optional frozenset of pronoun strings; if None, loads from fr lang config

    Returns:
        mentions_by_entity enriched in-place (also returned for convenience)
    """
    if pronouns is None:
        pronouns = frozenset(load_lang_config("fr").get("pronouns", []))

    if not chapters:
        return mentions_by_entity

    # Build name→canonical lookup
    persons = [e for e in entities if e.get("type") == "PERSON" and e.get("relevant", True)]
    name_to_canonical: dict[str, str] = {}
    for entity in persons:
        canonical = entity["canonical_name"]
        name_to_canonical[canonical.lower()] = canonical
        for alias in entity.get("aliases", []):
            if len(alias) >= 4:
                name_to_canonical[alias.lower()] = canonical

    if not name_to_canonical:
        return mentions_by_entity

    if nlp is None:
        try:
            nlp, _ = load_spacy_model("fr_core_news_lg")
        except Exception as e:
            print(f"[WARN] spaCy load failed: {e}", file=sys.stderr)
            return mentions_by_entity

    total_added = 0

    for chapter_id, text in chapters.items():
        if not text or not text.strip():
            continue

        try:
            doc = nlp(text)
        except Exception as e:
            print(f"[WARN] spaCy failed on {chapter_id}: {e}", file=sys.stderr)
            continue

        active_entity: str | None = None
        silence_count: int = 0

        for sent in doc.sents:
            # Find PERSON entities in this sentence
            sent_persons = []
            for ent in sent.ents:
                if ent.label_ == "PER":
                    canon = name_to_canonical.get(ent.text.lower())
                    if canon:
                        sent_persons.append(canon)

            if sent_persons:
                # Update active entity (last seen person in sentence)
                active_entity = sent_persons[-1]
                silence_count = 0
                continue

            # No PERSON in this sentence
            silence_count += 1
            if silence_count > silence_window:
                active_entity = None

            if active_entity is None:
                continue

            # Check for pronouns
            has_pronoun = any(
                token.pos_ == "PRON" and token.text.lower() in pronouns
                for token in sent
            )
            if not has_pronoun:
                continue

            # Add sentence to active entity's mentions
            sentence = sent.text.strip()
            if not sentence:
                continue

            if active_entity not in mentions_by_entity:
                mentions_by_entity[active_entity] = {}
            if chapter_id not in mentions_by_entity[active_entity]:
                mentions_by_entity[active_entity][chapter_id] = []
            existing = mentions_by_entity[active_entity][chapter_id]
            if sentence not in existing:
                existing.append(sentence)
                total_added += 1

    print(f"[coref] Pronoun sentences added: {total_added}", file=sys.stderr)
    return mentions_by_entity


# Alias for public API used in tests and main()
enrich_mentions_with_heuristic = enrich_mentions_with_coref


# ---------------------------------------------------------------------------
# fastcoref / LingMessCoref — accurate coreference (STU-237)
# ---------------------------------------------------------------------------

def _patch_attn_eager() -> None:
    """Force attn_implementation='eager' for AutoModel.from_config.

    LingMessCoref (LongformerModel) doesn't support SDPA in transformers >= 4.45.
    See: https://github.com/huggingface/transformers/issues/28005
    """
    import transformers

    if getattr(transformers.AutoModel.from_config, "_patched_eager", False):
        return
    _orig = transformers.AutoModel.from_config.__func__

    @classmethod  # type: ignore[misc]
    def _patched(cls, config, **kwargs):  # type: ignore[misc]
        kwargs.setdefault("attn_implementation", "eager")
        return _orig(cls, config, **kwargs)

    _patched._patched_eager = True  # type: ignore[attr-defined]
    transformers.AutoModel.from_config = _patched


def _patch_lingmess_post_init() -> None:
    """Run PreTrainedModel.post_init where LingMessModel calls init_weights (STU-2232).

    transformers 5 sets all_tied_weights_keys in post_init, which from_pretrained
    then reads; fastcoref 2.1.6's LingMessModel.__init__ ends with init_weights
    instead, so loading fails with "'LingMessModel' object has no attribute
    'all_tied_weights_keys'". post_init ends with init_weights itself, and sets
    the attribute first, so the guard below calls the original exactly once.
    No-op before transformers 5.
    """
    from fastcoref.coref_models.modeling_lingmess import LingMessModel
    from transformers import PreTrainedModel

    if not hasattr(PreTrainedModel, "get_expanded_tied_weights_keys"):
        return
    if getattr(LingMessModel.init_weights, "_patched_post_init", False):
        return
    _orig = LingMessModel.init_weights

    def _patched(self):  # type: ignore[no-untyped-def]
        if "all_tied_weights_keys" not in self.__dict__:
            return self.post_init()
        return _orig(self)

    _patched._patched_post_init = True  # type: ignore[attr-defined]
    LingMessModel.init_weights = _patched


def _with_untruncated_remainder(resolved_chunk: str, text: str, max_chars: int) -> str:
    """Splice the part of `text` past `max_chars` back onto `resolved_chunk`.

    coref only ever sees the first `max_chars` characters of a chapter; the
    resolved chunk it returns must not silently stand in for the whole
    chapter (STU-775: chapters_resolved.json was overwriting complete
    chapters with an 8000-char-truncated prefix, dropping the rest — e.g.
    Alice's entire epilogue). The remainder keeps its original pronouns
    (coref never touched it), which is strictly better than losing the text.
    """
    if max_chars > 0 and len(text) > max_chars:
        return resolved_chunk + text[max_chars:]
    return resolved_chunk


def _patch_fastcoref_resolved_text() -> None:
    """Make fastcoref's resolved_text rewrite pronouns only, without doubling "'s".

    FastCorefResolver._core_logic_part replaces every mention of a cluster with
    its head, names included: a wrong link turns "the Queen" into "the
    Duchess", and that sentence then passes the quote gate for the Duchess
    (STU-2230, 20 of 57 added passages on Alice). Only a pronoun is
    rewritten; a mention that already names someone keeps the book's name.

    It also appends "'s" to the antecedent whenever the pronoun being replaced
    is possessive (PRP$/POS/BEZ tag), even when the cluster head is already
    possessive ("Alice's"), producing "Alice's's" (STU-775).
    """
    from fastcoref.spacy_component.spacy_component import FastCorefResolver

    if getattr(FastCorefResolver._core_logic_part, "_patched_resolved_text", False):
        return

    def _patched(self, document, coref, resolved, mention_span):  # type: ignore[no-untyped-def]
        char_span = document.char_span(coref[0], coref[1])
        if any(token.pos_ != "PRON" for token in char_span):
            return resolved
        final_token = char_span[-1]
        final_token_tag = str(final_token.tag_).lower()
        is_possessive_pronoun = any(
            option.lower() in final_token_tag for option in ["prp$", "pos", "bez"]
        )
        mention_text = mention_span.text
        if is_possessive_pronoun and not mention_text.endswith("'s"):
            resolved[char_span.start] = mention_text + "'s" + final_token.whitespace_
        else:
            resolved[char_span.start] = mention_text + final_token.whitespace_
        for i in range(char_span.start + 1, char_span.end):
            resolved[i] = ""
        return resolved

    _patched._patched_resolved_text = True  # type: ignore[attr-defined]
    FastCorefResolver._core_logic_part = _patched


def _patch_datasets_pickler_py314() -> None:
    """Make datasets' Pickler._batch_setitems accept the Python 3.14 pickle API.

    Python 3.14 stdlib pickle calls _batch_setitems(items, obj); the override in
    datasets < 4.4 (utils/_dill.py, used by fastcoref for dataset fingerprinting)
    only accepts (items), which crashes every coref inference with
    "Pickler._batch_setitems() takes 2 positional arguments but 3 were given".
    Fixed upstream in datasets 4.4.0. No-ops on older Pythons, on fixed datasets
    versions, and when datasets is absent.
    """
    if sys.version_info < (3, 14):
        return
    try:
        import inspect
        import pickle as _pickle

        from datasets.utils import _dill as _ds_dill

        params = inspect.signature(_ds_dill.Pickler._batch_setitems).parameters
        if len(params) > 2 or any(
            p.kind is inspect.Parameter.VAR_POSITIONAL for p in params.values()
        ):
            return  # datasets >= 4.4 already compatible

        # Same semantics as datasets 4.3's override (sorted keys for stable
        # fingerprints), with the obj argument passed through to the stdlib.
        def _batch_setitems(self, items, obj=None):  # type: ignore[no-untyped-def]
            if getattr(self, "_legacy_no_dict_keys_sorting", False):
                return _pickle._Pickler._batch_setitems(self, items, obj)
            try:
                items = sorted(items)
            except Exception:
                from datasets.fingerprint import Hasher

                items = sorted(items, key=lambda x: Hasher.hash(x[0]))
            return _pickle._Pickler._batch_setitems(self, items, obj)

        _ds_dill.Pickler._batch_setitems = _batch_setitems
    except Exception:
        return


def _pronouns_for_model(spacy_model: str) -> frozenset:
    """Pronoun cue set for the language inferred from the spaCy model name."""
    return frozenset(load_lang_config(infer_language(spacy_model) or "en").get("pronouns", []))


def _find_sentence_containing(text: str, char_start: int) -> str:
    """Return the sentence in text that contains the character at char_start."""
    for start, end, sentence in _sentence_spans(text):
        if start <= char_start < end:
            return sentence
    return text[max(0, char_start - 80):min(len(text), char_start + 120)].strip()


def _decode_mention_offsets(mention: object) -> tuple[int, int] | None:
    """Extract (start_char, end_char) from a fastcoref mention object."""
    if hasattr(mention, "start_char"):
        return mention.start_char, mention.end_char  # type: ignore[attr-defined]
    if isinstance(mention, (tuple, list)) and len(mention) == 2:
        try:
            return int(mention[0]), int(mention[1])
        except (ValueError, TypeError):
            pass
    # String repr "(110, 112)"
    try:
        coords = str(mention).strip("()").split(",")
        return int(coords[0].strip()), int(coords[1].strip())
    except Exception:
        return None


def _process_chapter_clusters(
    raw_clusters: list,
    chunk: str,
    chapter_id: str,
    name_to_canonical: dict[str, str],
    pronouns: frozenset | None = None,
) -> list[tuple[str, str, str]]:
    """Process fastcoref clusters for one chapter chunk.

    Returns a deduplicated list of (canonical_name, chapter_id, sentence) tuples.
    """
    if pronouns is None:
        pronouns = frozenset(load_lang_config("fr").get("pronouns", []))

    results: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    for cluster in raw_clusters:
        decoded: list[tuple[str, int, int]] = []
        for mention in cluster:
            offsets = _decode_mention_offsets(mention)
            if offsets is None:
                continue
            start, end = offsets
            if 0 <= start < end <= len(chunk):
                decoded.append((chunk[start:end], start, end))

        if not decoded:
            continue

        canonical: str | None = None
        for m_text, _, _ in sorted(decoded, key=lambda x: -len(x[0])):
            candidate = name_to_canonical.get(m_text.lower())
            if candidate:
                canonical = candidate
                break
            first_word = m_text.split()[0].lower() if m_text.split() else ""
            candidate = name_to_canonical.get(first_word)
            if candidate:
                canonical = candidate
                break

        if not canonical:
            continue

        for m_text, start, _ in decoded:
            tokens = m_text.lower().split()
            is_pronoun = (len(tokens) == 1 and tokens[0] in pronouns) or (
                len(tokens) <= 2
                and any(t in pronouns for t in tokens)
                and m_text.lower() not in name_to_canonical
            )
            if not is_pronoun:
                continue

            sentence = _find_sentence_containing(chunk, start)
            if sentence:
                key = (canonical, chapter_id, sentence)
                if key not in seen:
                    seen.add(key)
                    results.append((canonical, chapter_id, sentence))

    return results


def _resolve_coref_device(explicit: str | None = None) -> str:
    """Pick the device for coref inference.

    Auto-detects CUDA when no explicit device is given. LingMessCoref (590M)
    runs far faster on GPU; on CPU a full book is prohibitively slow — the
    original reason coref shipped disabled by default (STU-466).
    """
    if explicit:
        return explicit
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


def _coref_worker(args: tuple) -> tuple[list[tuple[str, str, str]], str, str | None, str | None]:
    """Worker function for ProcessPoolExecutor: load model + process one chapter.

    Each worker process loads its own LingMessCoref instance (~590 MB RAM).
    Must be a top-level function (picklable by multiprocessing).

    Args:
        args: (chapter_id, text, name_to_canonical, spacy_model, max_chars, pronouns, device)
            name_to_canonical: {lowercased_name: canonical_name}
            spacy_model: spaCy model name to load (e.g. "fr_core_news_lg")
            max_chars: character cap per chapter (0 = no cap)
            device: torch device for LingMessCoref ("cpu" or "cuda")

    Returns:
        (pairs, chapter_id, resolved_chunk, error) — pairs is a list of
        (canonical_name, chapter_id, sentence) tuples to be merged by the
        parent process, resolved_chunk is the coref-resolved text of the
        processed prefix with any untouched remainder past max_chars spliced
        back on (STU-763/775), or None on any error, which `error` then names.
    """
    # Tolerate the legacy 6-tuple (no device) for backward compatibility;
    # default to "cpu" as the old hardcoded behavior did.
    if len(args) >= 7:
        chapter_id, text, name_to_canonical, spacy_model, max_chars, pronouns, device = args[:7]
    else:
        chapter_id, text, name_to_canonical, spacy_model, max_chars, pronouns = args
        device = "cpu"
    if not text or not text.strip():
        return [], chapter_id, None, None

    chunk = text[:max_chars] if max_chars > 0 else text

    try:
        import spacy
        from fastcoref import spacy_component  # noqa: F401

        _patch_attn_eager()
        _patch_lingmess_post_init()
        _patch_datasets_pickler_py314()
        _patch_fastcoref_resolved_text()
        if device == "cpu":
            # Parallel CPU path: pin each worker to a single torch thread so N
            # worker processes don't each spawn all-core thread pools and
            # oversubscribe the machine (thrash, often slower than sequential).
            try:
                import torch

                torch.set_num_threads(1)
            except Exception:
                pass
        nlp = spacy.load(
            spacy_model,
            exclude=["parser", "lemmatizer", "ner", "textcat"],
        )
        nlp.add_pipe(
            "fastcoref",
            config={
                "model_architecture": "LingMessCoref",
                "model_path": "biu-nlp/lingmess-coref",
                "device": device,
            },
        )
        doc = nlp(chunk, component_cfg={"fastcoref": {"resolve_text": True}})
    except MemoryError:
        import sys as _sys
        print(f"[coref/worker] MemoryError on {chapter_id} — skipping", file=_sys.stderr)
        return [], chapter_id, None, "MemoryError"
    except Exception as e:
        import sys as _sys
        print(f"[coref/worker] Error on {chapter_id}: {e}", file=_sys.stderr)
        return [], chapter_id, None, f"{type(e).__name__}: {e}"

    raw_clusters = doc._.coref_clusters or []
    pairs = _process_chapter_clusters(raw_clusters, chunk, chapter_id, name_to_canonical, pronouns)
    resolved_chunk = _with_untruncated_remainder(doc._.resolved_text or chunk, text, max_chars)
    return pairs, chapter_id, resolved_chunk, None


def enrich_mentions_with_fastcoref(
    chapters: dict[str, str],
    entities: list[dict],
    mentions_by_entity: dict[str, dict[str, list[str]]],
    workers: int = 1,
    spacy_model: str = "fr_core_news_lg",
    max_chars: int = 8000,
    device: str | None = None,
) -> tuple[dict[str, dict[str, list[str]]], dict[str, str]]:
    """Enrich mentions using fastcoref + LingMessCoref for accurate coreference.

    For each chapter (first `max_chars` characters; 0 = full chapter), run LingMessCoref to get coreference
    clusters. For each cluster containing a known PERSON entity mention, find
    pronoun mentions in the same cluster and attribute their sentences to that
    entity.

    Raises RuntimeError naming the underlying error when fastcoref fails to
    load or no non-empty chapter comes back resolved (STU-2243); a single
    chapter failing is only warned about.

    Args:
        chapters: {chapter_id: full_text} from chapters.json
        entities: resolved entities (canonical_name, aliases, type, relevant)
        mentions_by_entity: existing {canonical → {chapter_id → [sentences]}}
        workers: number of parallel processes (default 1 = sequential).
                 Each worker loads its own model (~590 MB RAM per worker).
                 RAM budget: 1 worker=~3 GB, 4 workers=~10 GB, 8 workers=~20 GB.
                 Forced to 1 when running on GPU (a single card can't hold
                 N×590M in VRAM).
        spacy_model: spaCy model name to load (default "fr_core_news_lg").
        max_chars: character cap per chapter (default 8000, 0 = no cap).
        device: torch device ("cpu"/"cuda"). None auto-detects CUDA.

    Returns:
        (mentions_by_entity, resolved_chapters) — mentions_by_entity enriched
        in-place (also returned for convenience); resolved_chapters (STU-763)
        holds {chapter_id: full chapter text} for every chapter fastcoref
        actually processed — the coref-resolved first max_chars characters
        (pronouns replaced by canonical names) with any remainder past
        max_chars appended unresolved rather than dropped (STU-775) — empty
        when nothing was processed (no chapters or no PERSON roster).
    """
    if not chapters:
        return mentions_by_entity, {}

    # Build name → canonical lookup for PERSON entities
    persons = [e for e in entities if e.get("type") == "PERSON" and e.get("relevant", True)]
    name_to_canonical: dict[str, str] = {}
    for entity in persons:
        canonical = entity["canonical_name"]
        name_to_canonical[canonical.lower()] = canonical
        for alias in entity.get("aliases", []):
            if len(alias) >= 3:
                name_to_canonical[alias.lower()] = canonical

    if not name_to_canonical:
        return mentions_by_entity, {}

    if not any(text and text.strip() for text in chapters.values()):
        return mentions_by_entity, {}

    total_added = 0
    resolved_chapters: dict[str, str] = {}
    last_error: str | None = None
    pronouns = _pronouns_for_model(spacy_model)

    device = _resolve_coref_device(device)
    if device != "cpu" and workers > 1:
        print(
            f"[coref] device={device}: forcing workers=1 "
            f"(a single GPU can't hold {workers}×590M in VRAM)",
            file=sys.stderr,
        )
        workers = 1
    print(f"[coref] device={device}, workers={workers}", file=sys.stderr)

    if workers <= 1:
        # Sequential path — load model once, iterate chapters
        try:
            import spacy
            from fastcoref import spacy_component  # noqa: F401

            _patch_attn_eager()
            _patch_lingmess_post_init()
            _patch_datasets_pickler_py314()
            _patch_fastcoref_resolved_text()
            nlp = spacy.load(
                spacy_model,
                exclude=["parser", "lemmatizer", "ner", "textcat"],
            )
            nlp.add_pipe(
                "fastcoref",
                config={
                    "model_architecture": "LingMessCoref",
                    "model_path": "biu-nlp/lingmess-coref",
                    "device": device,
                },
            )
        except Exception as e:
            raise RuntimeError(f"fastcoref failed to load: {type(e).__name__}: {e}") from e

        for chapter_id, text in chapters.items():
            if not text or not text.strip():
                continue
            chunk = text[:max_chars] if max_chars > 0 else text
            try:
                doc = nlp(chunk, component_cfg={"fastcoref": {"resolve_text": True}})
            except Exception as e:
                print(f"[WARN] fastcoref inference failed on {chapter_id}: {e}", file=sys.stderr)
                last_error = f"{type(e).__name__}: {e}"
                continue

            resolved_chapters[chapter_id] = _with_untruncated_remainder(doc._.resolved_text or chunk, text, max_chars)
            raw_clusters = doc._.coref_clusters or []
            for canonical, cid, sentence in _process_chapter_clusters(raw_clusters, chunk, chapter_id, name_to_canonical, pronouns):
                if canonical not in mentions_by_entity:
                    mentions_by_entity[canonical] = {}
                if cid not in mentions_by_entity[canonical]:
                    mentions_by_entity[canonical][cid] = []
                existing = mentions_by_entity[canonical][cid]
                if sentence not in existing:
                    existing.append(sentence)
                    total_added += 1

    else:
        # Parallel path — one worker process per chapter, each loads own model
        from concurrent.futures import ProcessPoolExecutor
        import multiprocessing

        chapter_items = [
            (cid, text, name_to_canonical, spacy_model, max_chars, pronouns, device)
            for cid, text in chapters.items()
            if text and text.strip()
        ]

        actual_workers = min(workers, len(chapter_items), multiprocessing.cpu_count())
        print(
            f"[coref/parallel] {len(chapter_items)} chapters, {actual_workers} workers",
            file=sys.stderr,
        )

        try:
            with ProcessPoolExecutor(max_workers=actual_workers) as executor:
                all_results = list(executor.map(_coref_worker, chapter_items))
        except Exception as e:
            print(
                f"[WARN] Parallel coref failed ({type(e).__name__}: {e}) — falling back to sequential (workers=1)",
                file=sys.stderr,
            )
            return enrich_mentions_with_fastcoref(chapters, entities, mentions_by_entity, workers=1, spacy_model=spacy_model, max_chars=max_chars, device=device)

        # Merge results from all workers
        for pairs, resolved_chapter_id, resolved_chunk, error in all_results:
            last_error = error or last_error
            if resolved_chunk is not None:
                resolved_chapters[resolved_chapter_id] = resolved_chunk
            for canonical, chapter_id, sentence in pairs:
                if canonical not in mentions_by_entity:
                    mentions_by_entity[canonical] = {}
                if chapter_id not in mentions_by_entity[canonical]:
                    mentions_by_entity[canonical][chapter_id] = []
                existing = mentions_by_entity[canonical][chapter_id]
                if sentence not in existing:
                    existing.append(sentence)
                    total_added += 1

    if not resolved_chapters:
        raise RuntimeError(f"fastcoref resolved no chapter: {last_error}")
    print(f"[coref/fastcoref] Pronoun sentences added: {total_added}", file=sys.stderr)
    return mentions_by_entity, resolved_chapters


def run_test_mode(
    window_size: int,
    threshold: int,
    coref: bool = False,
    workers: int = 1,
    min_cooccurrence: int | None = None,
    min_chapters_together: int = DEFAULT_MIN_CHAPTERS_TOGETHER,
    coref_max_chars: int = 8000,
    coref_device: str | None = None,
) -> None:
    """Run with hardcoded Le Jeu de l'Ange data."""
    entities = [
        {"canonical_name": "David Martín", "type": "PERSON", "aliases": ["Martín", "David"], "relevant": True},
        {"canonical_name": "Pedro Vidal", "type": "PERSON", "aliases": ["Vidal"], "relevant": True},
        {"canonical_name": "Andreas Corelli", "type": "PERSON", "aliases": ["Corelli"], "relevant": True},
        {"canonical_name": "Isabella", "type": "PERSON", "aliases": ["Isa"], "relevant": True},
        {"canonical_name": "Cristina", "type": "PERSON", "aliases": [], "relevant": True},
    ]

    chapters = {
        "ch01": (
            "Vidal tendit le manuscrit à Martín en souriant. "
            "Martín retrouva Vidal au café de la rue Fernando. "
            "Martín écrivit toute la nuit. "
            "Vidal encouragea Martín à continuer son roman. "
            "Vidal rentra chez lui à minuit. "
            "Martín pensait souvent à Isabella."
        ),
        "ch02": (
            "Martín reçut une lettre de Corelli. "
            "Corelli proposa un contrat à Martín. "
            "Martín hésita longtemps avant d'accepter. "
            "Cristina observait Martín depuis le couloir. "
            "Martín ne remarqua pas Cristina."
        ),
        "ch03": (
            "Isabella retrouva Martín dans le parc. "
            "Martín et Isabella parlèrent des heures. "
            "Vidal arriva et interrompit leur conversation. "
            "Martín regarda Vidal avec méfiance. "
            "Corelli attendait Martín dans son bureau."
        ),
        "ch04": (
            "Il s'assit près de la fenêtre et contempla la nuit. "
            "Elle lui tendit la lettre sans un mot. "
            "Il la prit et la lut lentement."
        ),
    }

    mentions_by_entity: dict[str, dict[str, list[str]]] = {}
    if coref:
        mentions_by_entity, _resolved_chapters = enrich_mentions_with_fastcoref(chapters, entities, mentions_by_entity, workers=workers, max_chars=coref_max_chars, device=coref_device)

    relationships, stats = build_cooccurrence_graph(
        entities, chapters, window_size, threshold,
        min_cooccurrence=min_cooccurrence,
        min_chapters_together=min_chapters_together,
        mentions_by_entity=mentions_by_entity,
    )

    print(f"=== TEST MODE — relationship-extraction ===\n")
    print(f"Window size: {window_size}  |  Threshold: {threshold}\n")
    print(f"Top relationships (cooccurrence_count desc):\n")
    for rel in relationships[:20]:
        classified = f"  → {rel['relationship_type']}" if rel.get("relationship_type") else ""
        print(f"  {rel['entity_a']} ↔ {rel['entity_b']}")
        print(f"    count={rel['cooccurrence_count']}  chapters={rel['chapters']}{classified}")
        if rel.get("sample_contexts"):
            print(f"    sample: {rel['sample_contexts'][0][:80]}...")
        print()

    # Validation
    top_pairs = {
        (r["entity_a"], r["entity_b"]) for r in relationships
    } | {
        (r["entity_b"], r["entity_a"]) for r in relationships
    }
    expected = [
        ("David Martín", "Pedro Vidal"),
        ("David Martín", "Andreas Corelli"),
        ("David Martín", "Isabella"),
        ("David Martín", "Cristina"),
    ]
    print("\n=== VALIDATION ===")
    all_ok = True
    for a, b in expected:
        found = (a, b) in top_pairs or (b, a) in top_pairs
        status = "✓" if found else "✗ MISSING"
        print(f"  {status}  {a} ↔ {b}")
        if not found:
            all_ok = False
    print(f"\n{'All expected pairs found.' if all_ok else 'SOME PAIRS MISSING — check algorithm.'}")

    print(f"\n=== STATS ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")


# STU-562: Studio failures that never reached the model — a killed subprocess, a
# non-zero exit, an unrecoverable stdout — are transient by construction and worth
# one more attempt. A missing CLI is not: retrying an absent binary only stalls.
_TRANSIENT_CLASSIFIER_ERRORS = frozenset(
    {"studio_run_timeout", "studio_run_failed", "studio_run_output_missing"}
)
_CLASSIFIER_MAX_ATTEMPTS = 2


def _run_studio_classifier_once(cmd: list[str], timeout_seconds: int) -> dict:
    try:
        result = subprocess.run(
            cmd, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=timeout_seconds
        )
    except FileNotFoundError:
        return {"error": "studio_cli_missing"}
    except subprocess.TimeoutExpired:
        return {"error": "studio_run_timeout"}

    if result.returncode != 0:
        return {"error": "studio_run_failed", "stderr": result.stderr}

    # The pipeline is `relationship-classifier-item` but its inner stage — the
    # name recorded in the run payload/log — is `relationship-classifier`.
    stage_output = studio_io.stage_output_from_stdout(result.stdout or "", "relationship-classifier")
    if stage_output is None:
        return {"error": "studio_run_output_missing"}
    return stage_output


def classifier_item_input(
    rel: dict,
    *,
    novel_summary: str,
    role_contexts_a: list[str] | None = None,
    role_contexts_b: list[str] | None = None,
    book_config: dict | None = None,
) -> dict:
    """The one payload shape a classifier item receives, whatever dispatches it.

    Shared by the one-off subprocess caller below and the STU-589 map fan-out
    (`classify_relationships.py`) — the type vocabulary travels with the payload
    (STU-477), so no caller can dispatch a pair without one. ``book_config`` adds
    the types only this novel has (STU-472); absent ⇒ the generic vocabulary alone.
    """
    return {
        "entity_a": rel["entity_a"],
        "entity_b": rel["entity_b"],
        "cooccurrence_count": rel.get("cooccurrence_count", 0),
        "sample_contexts": rel.get("sample_contexts", []),
        "role_contexts_a": role_contexts_a or [],
        "role_contexts_b": role_contexts_b or [],
        "novel_summary": novel_summary or "",
        "relationship_types": relationship_definitions(book_config=book_config),
        "confidence_levels": confidence_definitions(),
        # STU-556: when the schema-discovery pass already typed the pair, its type
        # and direction are authoritative — the classifier writes prose and grades
        # confidence for THIS type rather than deciding it. null ⇒ legacy typing.
        "relationship_type": rel.get("relationship_type"),
        "direction": rel.get("direction"),
        "evidence": rel.get("evidence"),
    }


def _run_studio_classifier_item(
    rel: dict,
    *,
    novel_summary: str,
    additional_context: str,
    role_contexts_a: list[str] | None = None,
    role_contexts_b: list[str] | None = None,
    book_config: dict | None = None,
    timeout_seconds: int | None = None,
    max_attempts: int = _CLASSIFIER_MAX_ATTEMPTS,
) -> dict:
    """Invoke Studio to classify one relationship pair via relationship-classifier-item pipeline.

    One-off dispatch — the eval harness and `--live` tooling. The production
    path (`classify_relationships.py`) fans the pairs out through the engine
    map stage instead (STU-589) and does not come through here.

    ``role_contexts_a``/``role_contexts_b`` (STU-496) are per-entity excerpts that
    establish each entity's role/status/faction. They let the classifier type a
    structurally-related pair that never shares a dyadic scene (rival Champions,
    institutional employer, narrator-attributed mediated causation) without
    inventing a fake dyadic quote. Empty ⇒ interaction-grounded classification only.

    A transient Studio failure (STU-562) is retried up to ``max_attempts`` times; a
    persistent failure returns its ``{"error": ...}`` so the caller can mark the pair
    as unjudged rather than conflate it with a real decline.
    """
    item_input = classifier_item_input(
        rel,
        novel_summary=novel_summary,
        role_contexts_a=role_contexts_a,
        role_contexts_b=role_contexts_b,
        book_config=book_config,
    )
    # STU-751: the pipeline classifies a batch now, not one pair — this one-off
    # dispatcher sends a batch of exactly one and unwraps its lone result, so its
    # own callers (the eval harness) keep receiving the flat classification shape.
    batch_input = {"pairs": [item_input]}

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".yaml", delete=False) as tmp:
        yaml.safe_dump(batch_input, tmp, sort_keys=False, allow_unicode=True)
        input_path = tmp.name

    if timeout_seconds is None:
        # A local reasoning model can outlast 120 s per pair (STU-1766).
        timeout_seconds = int(os.environ.get("RELATIONSHIP_CLASSIFIER_TIMEOUT_S", "120"))
    cmd = ["studio", "run", "relationship-classifier-item", "--input-file", input_path, "--json"]
    try:
        outcome: dict = {"error": "studio_run_output_missing"}
        for _ in range(max(1, max_attempts)):
            outcome = _run_studio_classifier_once(cmd, timeout_seconds)
            if outcome.get("error") not in _TRANSIENT_CLASSIFIER_ERRORS:
                break
        return _unwrap_single_classification(outcome)
    finally:
        Path(input_path).unlink(missing_ok=True)


def _unwrap_single_classification(outcome: dict) -> dict:
    """The lone entry of a batch-of-one `classifications` list, or the error as-is.

    STU-751: the stage always returns a batch now; this keeps
    `_run_studio_classifier_item`'s return shape (a flat classification dict)
    unchanged for its existing callers.
    """
    if "error" in outcome:
        return outcome
    classifications = outcome.get("classifications")
    if not isinstance(classifications, list) or not classifications or not isinstance(classifications[0], dict):
        return {"error": "studio_run_output_missing"}
    return classifications[0]


_NON_INTERPERSONAL_TYPES = frozenset({"PLACE", "OTHER"})


def _should_classify_pair(rel: dict, entity_types: dict[str, str]) -> bool:
    """Return False if either entity has a non-interpersonal type (PLACE, OTHER)."""
    for key in ("entity_a", "entity_b"):
        etype = entity_types.get(rel.get(key, ""), "")
        if etype in _NON_INTERPERSONAL_TYPES:
            return False
    return True


def _load_mentions_from_files(processing_dir: Path) -> dict[str, dict[str, list[str]]]:
    """
    Load mentions_by_chapter from per-type entity files written by entity-extraction.
    Returns {first_raw_mention: {chapter_id: [sentences]}}.
    Files are read from the processing_dir for the book.
    """
    mentions: dict[str, dict[str, list[str]]] = {}
    type_files = {
        "persons_full.json": "persons_full",
        "places_full.json": "places_full",
        "orgs_full.json": "orgs_full",
    }

    for filename, key in type_files.items():
        p = processing_dir / filename
        if not p.exists():
            continue
        records = studio_io.load_full_file(p, key)
        for entity_id, entry in records.items():
            raw = entry.raw_mentions
            name = raw[0] if raw else entity_id
            mentions[name] = entry.mentions_by_chapter

    return mentions


def run_live_mode(
    window_size: int,
    threshold: int,
    paths: "BookPaths | None" = None,
    coref: bool = False,
    workers: int = 1,
    min_cooccurrence: int | None = None,
    min_chapters_together: int = DEFAULT_MIN_CHAPTERS_TOGETHER,
    coref_max_chars: int = 8000,
    coref_device: str | None = None,
) -> None:
    """Live mode: read persons_full.json, cluster entities, then run co-occurrence on real data."""
    import sys as _sys
    import importlib.util

    if paths is None:
        print("--live requires --book <path/to/book.yaml>", file=sys.stderr)
        sys.exit(1)

    persons_path = paths.processing / "persons_full.json"
    if not persons_path.exists():
        print(f"{persons_path} not found. Run make test-extraction first.", file=sys.stderr)
        sys.exit(1)

    # Load entity_clustering to reuse its build_clusters function
    clustering_path = os.path.join(os.path.dirname(__file__), "entity_clustering.py")
    spec = importlib.util.spec_from_file_location("entity_clustering", clustering_path)
    clustering_mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(clustering_mod)  # type: ignore[union-attr]

    persons_data = studio_io.load_full_file(persons_path, "persons_full")

    # Build entities dict in format expected by build_clusters
    clustering_input = {}
    raw_mentions_map: dict[str, dict[str, list[str]]] = {}  # entity_id → mentions_by_chapter
    for entity_id, entry in persons_data.items():
        raw = entry.raw_mentions
        if not raw:
            continue
        mention_count = sum(len(v) for v in entry.mentions_by_chapter.values())
        clustering_input[entity_id] = {
            "type": "PERSON",
            "raw_mentions": raw,
            "first_seen": entry.first_seen,
            "mention_count": mention_count or len(raw),
        }
        raw_mentions_map[entity_id] = entry.mentions_by_chapter

    clusters, unclustered = clustering_mod.build_clusters(clustering_input)

    # Build entities list from clusters
    entities = []
    # maps canonical_name → list of entity_ids in the cluster
    cluster_members: dict[str, list[str]] = {}

    _SALUTATION_PREFIXES = frozenset({"cher", "chère", "dear", "très"})

    def _pick_canonical(all_mentions: list[str], member_ids: list[str]) -> str:
        """
        Pick the best canonical name from a cluster's mentions.
        Prefer the most-mentioned form that:
          1. Is not all-caps
          2. Does not start with a salutation ('Cher', etc.)
          3. Has 1-3 real tokens after title stripping
        Falls back to the entity_clustering candidate if nothing qualifies.
        """
        # Score each mention by how many sentences it appears in across the book
        scores: dict[str, int] = {}
        for mention in all_mentions:
            count = 0
            for eid in member_ids:
                for sents in raw_mentions_map.get(eid, {}).values():
                    count += sum(1 for s in sents if mention.lower() in s.lower())
            scores[mention] = count

        def is_good(mention: str) -> bool:
            if mention == mention.upper() and len(mention) > 2:
                return False  # skip ALL-CAPS forms
            words = mention.split()
            if words and words[0].lower() in _SALUTATION_PREFIXES:
                return False  # skip salutations
            return True

        good_mentions = [m for m in all_mentions if is_good(m)]
        if not good_mentions:
            good_mentions = all_mentions

        return max(good_mentions, key=lambda m: scores.get(m, 0))

    for c in clusters:
        canonical = _pick_canonical(c["all_mentions"], c["entity_ids"])
        entities.append({
            "canonical_name": canonical,
            "type": "PERSON",
            "aliases": [m for m in c["all_mentions"] if m != canonical],
            "relevant": True,
        })
        cluster_members[canonical] = c["entity_ids"]

    for entity_id, entry in unclustered.items():
        raw = entry.get("raw_mentions", [])
        if not raw:
            continue
        canonical = max(raw, key=lambda n: len(n))
        entities.append({
            "canonical_name": canonical,
            "type": "PERSON",
            "aliases": [m for m in raw if m != canonical],
            "relevant": True,
        })
        cluster_members[canonical] = [entity_id]

    chapters_path = paths.processing / "chapters.json"
    if not chapters_path.exists():
        print(f"[ERROR] {chapters_path} not found — run make run-extraction first.", file=sys.stderr)
        sys.exit(1)
    with open(chapters_path, encoding="utf-8") as f:
        chapters = json.load(f).get("chapters", {})

    mentions_by_entity: dict[str, dict[str, list[str]]] = {}
    if coref:
        mentions_by_entity, _resolved_chapters = enrich_mentions_with_fastcoref(chapters, entities, mentions_by_entity, workers=workers, max_chars=coref_max_chars, device=coref_device)

    print(f"=== LIVE MODE — relationship-extraction ===\n")
    print(f"Loaded {len(entities)} persons from {persons_path}")
    print(f"Window size: {window_size}  |  Threshold: {threshold}\n")

    relationships, stats = build_cooccurrence_graph(
        entities, chapters, window_size, threshold,
        min_cooccurrence=min_cooccurrence,
        min_chapters_together=min_chapters_together,
        mentions_by_entity=mentions_by_entity,
    )

    print(f"Top 20 relations (cooccurrence_count desc):\n")
    for rel in relationships[:20]:
        print(f"  {rel['entity_a']} ↔ {rel['entity_b']}")
        print(f"    count={rel['cooccurrence_count']}  chapters={len(rel['chapters'])}")
        if rel.get("sample_contexts"):
            snippet = rel["sample_contexts"][0][:80]
            print(f"    sample: {snippet}...")
        print()

    print(f"=== STATS ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")

    # Fuzzy validation: look for expected pairs in top 20 using word-token matching
    def pair_found(name_a: str, name_b: str) -> bool:
        words_a = {w.lower() for w in name_a.split() if len(w) >= 4}
        words_b = {w.lower() for w in name_b.split() if len(w) >= 4}
        for rel in relationships[:20]:
            ea = rel["entity_a"].lower()
            eb = rel["entity_b"].lower()
            if any(w in ea for w in words_a) and any(w in eb for w in words_b):
                return True
            if any(w in eb for w in words_a) and any(w in ea for w in words_b):
                return True
        return False

    # Also check top 40 for rank reporting
    def pair_rank(name_a: str, name_b: str) -> int | None:
        words_a = {w.lower() for w in name_a.split() if len(w) >= 4}
        words_b = {w.lower() for w in name_b.split() if len(w) >= 4}
        for i, rel in enumerate(relationships):
            ea = rel["entity_a"].lower()
            eb = rel["entity_b"].lower()
            if any(w in ea for w in words_a) and any(w in eb for w in words_b):
                return i + 1
            if any(w in eb for w in words_a) and any(w in ea for w in words_b):
                return i + 1
        return None

    expected = [
        ("David Martín", "Pedro Vidal"),
        ("David Martín", "Andreas Corelli"),
        ("David Martín", "Isabella"),
    ]
    print(f"\n=== VALIDATION (top 20) ===")
    for a, b in expected:
        if pair_found(a, b):
            print(f"  ✓  {a} ↔ {b}")
        else:
            rank = pair_rank(a, b)
            rank_info = f" (rank #{rank})" if rank else " (not found)"
            print(f"  ✗ NOT IN TOP 20{rank_info}  {a} ↔ {b}")


def main() -> None:
    args = sys.argv[1:]

    window_size = DEFAULT_WINDOW
    threshold = DEFAULT_THRESHOLD

    if "--window" in args:
        idx = args.index("--window")
        window_size = int(args[idx + 1])

    if "--threshold" in args:
        idx = args.index("--threshold")
        threshold = int(args[idx + 1])

    coref = "--coref" in args

    workers = 1
    if "--workers" in args:
        idx = args.index("--workers")
        workers = int(args[idx + 1])

    coref_max_chars = 8000
    if "--coref-max-chars" in args:
        idx = args.index("--coref-max-chars")
        coref_max_chars = int(args[idx + 1])

    coref_device = None
    if "--coref-device" in args:
        idx = args.index("--coref-device")
        coref_device = args[idx + 1]

    min_cooccurrence = None
    if "--min-cooccurrence" in args:
        idx = args.index("--min-cooccurrence")
        min_cooccurrence = int(args[idx + 1])

    min_chapters_together = DEFAULT_MIN_CHAPTERS_TOGETHER
    if "--min-chapters" in args:
        idx = args.index("--min-chapters")
        min_chapters_together = int(args[idx + 1])

    if "--test" in args:
        run_test_mode(
            window_size, threshold, coref=coref, workers=workers,
            min_cooccurrence=min_cooccurrence,
            min_chapters_together=min_chapters_together,
            coref_max_chars=coref_max_chars,
            coref_device=coref_device,
        )
        return

    if "--live" in args:
        book_yaml = None
        if "--book" in args:
            idx = args.index("--book")
            book_yaml = args[idx + 1]
        live_paths = book_paths_from_yaml(book_yaml) if book_yaml else None
        if live_paths is None:
            run_live_mode(
                window_size, threshold, coref=coref, workers=workers,
                min_cooccurrence=min_cooccurrence,
                min_chapters_together=min_chapters_together,
                coref_max_chars=coref_max_chars,
                coref_device=coref_device,
            )
        else:
            run_live_mode(
                window_size, threshold, live_paths, coref=coref, workers=workers,
                min_cooccurrence=min_cooccurrence,
                min_chapters_together=min_chapters_together,
                coref_max_chars=coref_max_chars,
                coref_device=coref_device,
            )
        return

    payload = studio_io.read_payload()

    prev_outputs = payload.get("previous_outputs", {})
    resolution_output = (
        prev_outputs.get("alias-resolution")
        or prev_outputs.get("resolve-clusters")
        or prev_outputs.get("entity-resolution")
        or {}
    )
    entities = resolution_output.get("entities", [])

    if not entities:
        json.dump({"error": "missing resolve-clusters output"}, sys.stdout, ensure_ascii=False)
        sys.exit(1)

    do_coref = False
    min_cooccurrence_val = None
    min_chapters_together = DEFAULT_MIN_CHAPTERS_TOGETHER
    spacy_model = "fr_core_news_lg"
    coref_max_chars = 8000
    coref_device: str | None = None
    pronouns: frozenset = frozenset(load_lang_config("fr").get("pronouns", []))
    book_config: dict = {}
    raw_context = payload.get("additional_context", "")
    if raw_context:
        try:
            additional = yaml.safe_load(raw_context) or {}
            book_config = additional
            do_coref = bool(additional.get("coref", False))
            coref_max_chars = int(additional.get("coref_max_chars", 8000))
            coref_device = additional.get("coref_device")
            window_size = int(additional.get("window", window_size))
            threshold = int(additional.get("threshold", threshold))
            workers = int(additional.get("workers", workers))
            min_cooccurrence_val = additional.get("min_cooccurrence")
            if min_cooccurrence_val is not None:
                min_cooccurrence_val = int(min_cooccurrence_val)
            min_chapters_together = int(additional.get("min_chapters_together", DEFAULT_MIN_CHAPTERS_TOGETHER))
            spacy_model = additional.get("spacy_model", "fr_core_news_lg")
            language = (
                additional.get("export", {}).get("categories", {}).get("language")
                or infer_language(spacy_model)
            )
            lang_cfg = load_lang_config(language)
            pronouns = frozenset(lang_cfg.get("pronouns", []))
        except Exception:
            min_cooccurrence_val = None
            min_chapters_together = DEFAULT_MIN_CHAPTERS_TOGETHER
            spacy_model = "fr_core_news_lg"
            pronouns = frozenset(load_lang_config("fr").get("pronouns", []))

    paths = studio_io.paths_from_payload(payload, strict=False)
    chapters_path = paths.processing / "chapters.json" if paths else None
    if chapters_path is not None and chapters_path.exists():
        with open(chapters_path, encoding="utf-8") as f:
            chapters = json.load(f).get("chapters", {})
    else:
        # Unit-test mode: no book, no text, no graph.
        print("[WARN] chapters.json not found — no relationships to build.", file=sys.stderr)
        chapters = {}

    mentions_by_entity: dict[str, dict[str, list[str]]] = {}
    if do_coref:
        mentions_by_entity, resolved_chapters = enrich_mentions_with_fastcoref(
            chapters, entities, mentions_by_entity, workers=workers, spacy_model=spacy_model, max_chars=coref_max_chars, device=coref_device
        )
        # STU-763: chapters_resolved.json — pronouns replaced by canonical names,
        # so a pronoun-only fact search-hits under the entity's own name
        # (wiki_creator.book_search.load_chapters prefers it when present).
        # Chapters fastcoref didn't touch (empty text, inference error) keep
        # their original text, so the file stays a complete chapters.json variant.
        if paths is not None and resolved_chapters:
            full_resolved = dict(chapters)
            full_resolved.update(resolved_chapters)
            with open(paths.processing / "chapters_resolved.json", "w", encoding="utf-8") as f:
                json.dump({"chapters": full_resolved}, f, ensure_ascii=False)

    relationships, stats = build_cooccurrence_graph(
        entities, chapters, window_size, threshold,
        min_cooccurrence=min_cooccurrence_val,
        min_chapters_together=min_chapters_together,
        mentions_by_entity=mentions_by_entity,
    )

    narrator = resolution_output.get("narrator", None)

    # Persist the co-occurrence graph so the standalone classify_relationships.py
    # step (a later pipeline) can read it from disk — disk is the bus across
    # pipelines. Folded in from the former save-relationships passthrough (STU-590).
    if paths is not None:
        paths.processing.mkdir(parents=True, exist_ok=True)
        bundle = RelationshipBundle(
            entities=entities,
            relationships=[Relationship(**r) for r in relationships],
            stats=stats,
            narrator=narrator,
        )
        studio_io.save_artifact(paths.processing / "relationships.json", bundle, RelationshipBundle)

    json.dump({
        "entities": entities,
        "relationships": relationships,
        "stats": stats,
        "narrator": narrator,
    }, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
