#!/usr/bin/env python3
"""
Stage 2.5: Entity Clustering (deterministic, zero LLM)
Groups entity candidates by name similarity before LLM-based resolution.

Pipeline position:
  epub-parse → entity-extraction → **entity-clustering** → entity-resolution → wiki-generation

Input (via Studio context):
  previous_outputs.entity-extraction: { "entities_for_resolution": { entity_id: { type, raw_mentions, first_seen } } }

Output (stdout):
  {
    "clusters": [
      {
        "cluster_id": "cluster_001",
        "type": "PERSON",
        "canonical_mentions": ["Martín", "David Martín", "M. Martín", "Monsieur Martín", "David"],
        "entity_ids": ["entity_001", "entity_003", "entity_012", ...],
        "first_seen": "ch01"
      },
      ...
    ],
    "stats": {
      "input_entities": 549, "output_clusters": 7,
      "unclustered_wrapped": 2, "total_items": 9, "reduction_pct": 60
    }
  }

Standalone test mode:
  python scripts/entity_clustering.py --test
  Runs on hardcoded entities simulating Le Jeu de l'Ange.

Algorithm:
  1. Token overlap with title stripping (subset matching)
  2. Jaro-Winkler on normalized names (orthographic variants, threshold 0.92)
  3. Union-Find for transitive closure (A~B and B~C → {A,B,C})

Safety rules:
  - Single given names (1 token, ≤8 chars) only cluster with longer names, never with each other
  - Title prefixes (M., Monsieur, inspecteur, etc.) are stripped before comparison
  - Accents are normalized for comparison but preserved in output
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path


from wiki_creator.canonicalize import (
    canonical_key,
    canonical_tokens,
    fold_tokens,
    fold_vocabulary,
    is_bare_role,
    takes_definite_article,
)
from wiki_creator.book_search import full_text, load_chapters
from wiki_creator.canon import series_aliases
from wiki_creator.entity_taxonomy import resolution_types
from wiki_creator.paths import book_paths_from_epub, book_paths_from_yaml
from wiki_creator.registry import Registry

# --- Configuration ---

# Title prefixes to strip before name comparison. No vocabulary is hardcoded here
# (STU-518): the leading honorifics/particles/articles live in
# cue_words/<lang>.json `title_prefixes`, unioned with `person_cue_words` (which
# also carries strippable titles like "king"/"roi"). Unknown language → empty set.
TITLE_PREFIXES: frozenset[str] = frozenset()

def load_title_prefixes(language: str | None = None) -> frozenset[str]:
    """Return the leading tokens stripped before name comparison: the language's
    `title_prefixes` ∪ `person_cue_words` ∪ `determiners`.

    Determiners (STU-636) fold a bare article into the name it leads, so
    ``The Queen`` and ``Queen`` share a comparison key. ``tokenize_name`` never
    strips the last token, so a bare role (``Queen``) survives as its own key
    while ``The King`` still stays off ``The Queen`` (``king`` != ``queen``)."""
    if not language:
        return TITLE_PREFIXES
    try:
        from wiki_creator.lang import load_lang_config
        lang_cfg = load_lang_config(language)
        prefixes = frozenset(w.lower() for w in lang_cfg.get("title_prefixes", []))
        person_cues = frozenset(w.lower() for w in lang_cfg.get("person_cue_words", []))
        determiners = frozenset(w.lower() for w in lang_cfg.get("determiners", []))
        return prefixes | person_cues | determiners
    except Exception as exc:
        import logging
        logging.warning("load_title_prefixes: could not load cue_words for language %r: %s", language, exc)
        return TITLE_PREFIXES


def load_name_connectors(language: str | None = None) -> frozenset[str]:
    """Return genitive/name connectors (of, de, du, …) from cue_words/{lang}.json.

    Used by the cross-type guard to recognise a place toponym embedded in a
    person's relational title ("King of Adarlan"). Degrades to an empty set when
    no language is known — the guard then simply does not fire (no hardcoded
    fallback vocabulary, per project convention)."""
    if not language:
        return frozenset()
    try:
        from wiki_creator.lang import load_lang_config
        lang_cfg = load_lang_config(language)
        return frozenset(w.lower() for w in lang_cfg.get("name_connectors", []))
    except Exception as exc:
        import logging
        logging.warning("load_name_connectors: could not load cue_words for language %r: %s", language, exc)
        return frozenset()


def load_determiners(language: str | None = None) -> tuple[str, ...]:
    """Return the language's determiners from cue_words/{lang}.json — the
    articles the series-registry matching key strips (STU-742). Unknown language
    → empty, which still folds case, accents, punctuation and spacing."""
    if not language:
        return ()
    try:
        from wiki_creator.lang import load_lang_config
        return tuple(load_lang_config(language).get("determiners", []))
    except Exception as exc:
        import logging
        logging.warning("load_determiners: could not load cue_words for language %r: %s", language, exc)
        return ()


def load_role_words(ctx: dict, language: str | None = None) -> frozenset[str]:
    """Return the book's titles: its declared `classification.role_words` plus
    the language's `person_cue_words`, the list alias-resolution reads."""
    declared = (ctx.get("classification") or {}).get("role_words") or []
    return frozenset(declared) | _extend_from_lang(frozenset(), "person_cue_words", language)


JW_THRESHOLD = 0.92  # Jaro-Winkler threshold for orthographic variant matching
# Tie-break order when a cluster spans multiple types (STU-505: from base.yaml).
TYPE_PRECEDENCE = resolution_types()

# Gender-discriminating title sets, loaded from cue_words/<lang>.json
# `{masculine,feminine}_titles` and `_ranks` (STU-452, STU-518) — no hardcoded
# vocabulary here. Unknown language → empty sets (gender rule simply never fires).
MASCULINE_TITLES: frozenset[str] = frozenset()
FEMININE_TITLES: frozenset[str] = frozenset()


def load_masculine_titles(language: str | None = None) -> frozenset[str]:
    """Return MASCULINE_TITLES extended with `masculine_titles` and `masculine_ranks`
    from cue_words/{lang}.json."""
    titles = _extend_from_lang(MASCULINE_TITLES, "masculine_titles", language)
    return _extend_from_lang(titles, "masculine_ranks", language)


def load_feminine_titles(language: str | None = None) -> frozenset[str]:
    """Return FEMININE_TITLES extended with `feminine_titles` and `feminine_ranks`
    from cue_words/{lang}.json."""
    titles = _extend_from_lang(FEMININE_TITLES, "feminine_titles", language)
    return _extend_from_lang(titles, "feminine_ranks", language)


def load_ranks(language: str | None = None) -> frozenset[str]:
    """Return the titles that rank a person ("king", "comte"), without the
    honorifics of `title_prefixes`: "M. de Bréville" may be the count."""
    ranks = _extend_from_lang(frozenset(), "person_cue_words", language)
    ranks |= load_masculine_titles(language) | load_feminine_titles(language)
    honorifics = _extend_from_lang(frozenset(), "title_prefixes", language)
    # Folded so "mr." also removes the undotted "mr" of the rank lists.
    return fold_vocabulary(ranks) - fold_vocabulary(honorifics)


def load_country_words(language: str | None = None) -> frozenset[str]:
    """Return the generic words a land's name opens with ("kingdom", "royaume")."""
    return _extend_from_lang(frozenset(), "country_words", language)


def _extend_from_lang(base: frozenset[str], key: str, language: str | None) -> frozenset[str]:
    if not language:
        return base
    try:
        from wiki_creator.lang import load_lang_config
        lang_cfg = load_lang_config(language)
        return base | frozenset(w.lower() for w in lang_cfg.get(key, []))
    except Exception as exc:
        import logging
        logging.warning("_extend_from_lang: could not load cue_words[%r] for language %r: %s", key, language, exc)
        return base


# --- String utilities ---

def tokenize_name(name: str, title_prefixes: frozenset[str] = TITLE_PREFIXES) -> list[str]:
    """The registry's comparison tokens for a name (STU-724), stripping this
    book's leading title/determiner prefixes."""
    return canonical_tokens(name, title_prefixes)


def _canonical_score(
    mention: str, title_prefixes: frozenset[str] = TITLE_PREFIXES, weight: int = 0
) -> tuple[bool, int, int, int]:
    """Rank a surface form for use as the cluster's canonical name.

    A cased form beats an ALL-CAPS one (STU-701: a small-caps chapter opener
    yields "DOROTHY" beside "Dorothy"). Then most substantive tokens wins
    ("Pedro Vidal" > "Vidal"), then the most mentioned (STU-2300: "Mr. Wizard"
    and "Wizard" strip to one token, and raw-mention order chose between
    them), then the longest."""
    tokens = tokenize_name(mention, title_prefixes)
    # A one-letter token is a possessive's "s" ("Nausicaä 's") or an initial.
    substantive = [t for t in tokens if len(t) > 1]
    return (not mention.isupper(), len(substantive), weight, len(" ".join(tokens)))


def _surface_weights(eids: list[str], entities: dict, book_text: str = "") -> dict[str, int]:
    """Mentions behind each surface of a cluster: its occurrences in the book,
    else the mentions of the entities carrying it. The entity count credits a
    rare surface with its entity's common one ("Nausicaä's" with "Nausicaä")."""
    mentions = {m for eid in eids for m in entities[eid].get("raw_mentions", [])}
    if book_text:
        return {m: _count_word(m, book_text) for m in mentions}
    weights: dict[str, int] = defaultdict(int)
    for eid in eids:
        for mention in set(entities[eid].get("raw_mentions", [])):
            weights[mention] += _entity_weight(entities[eid])
    return weights


def _count_word(word: str, text: str) -> int:
    """Occurrences of ``word`` not inside a longer word. One regex scan of a
    whole tome per surface cost 30 s per tome."""
    count, i, end = 0, text.find(word), len(word)
    while i != -1:
        before = text[i - 1] if i else " "
        after = text[i + end] if i + end < len(text) else " "
        if not (before.isalnum() or before == "_" or after.isalnum() or after == "_"):
            count += 1
        i = text.find(word, i + 1)
    return count


def _pick_canonical(
    mentions: list[str], weights: dict[str, int], title_prefixes: frozenset[str]
) -> str:
    return max(mentions, key=lambda m: (_canonical_score(m, title_prefixes, weights.get(m, 0)), m))


def _single_canonical(entity: dict, eid: str) -> str:
    """An unclustered entity's name: its first cased surface ("MURTAGH" opens chapters)."""
    mentions = entity.get("raw_mentions") or [eid]
    return next((m for m in mentions if not m.isupper()), mentions[0])


def extract_leading_titles(name: str, title_prefixes: frozenset[str] = TITLE_PREFIXES) -> frozenset[str]:
    """Return the set of title prefixes at the START of a name (stops at first non-title).

    Folded on both sides (STU-724), so the cue word ``m.`` matches the token
    ``M.`` writes."""
    prefixes = fold_vocabulary(title_prefixes)
    result = set()
    for token in fold_tokens(name):
        if token in prefixes:
            result.add(token)
        else:
            break
    return frozenset(result)


def has_conflicting_gender_title(
    name1: str,
    name2: str,
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
    masculine_titles: frozenset[str] = MASCULINE_TITLES,
    feminine_titles: frozenset[str] = FEMININE_TITLES,
) -> bool:
    """Rule 1: block merge if one name has a feminine title and the other a masculine title."""
    t1 = extract_leading_titles(name1, title_prefixes)
    t2 = extract_leading_titles(name2, title_prefixes)
    masculine, feminine = fold_vocabulary(masculine_titles), fold_vocabulary(feminine_titles)
    masc1, fem1 = bool(t1 & masculine), bool(t1 & feminine)
    masc2, fem2 = bool(t2 & masculine), bool(t2 & feminine)
    return (masc1 and fem2) or (fem1 and masc2)


def _land_ranks(
    name: str,
    ranks: frozenset[str],
    connectors: frozenset[str],
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
) -> frozenset[str]:
    """Return the ranks of a name that is a title of a place ("King of Ev",
    "Roi d'Ev"); empty when a person's own name follows the titles."""
    ranks_n, connectors_n = fold_vocabulary(ranks), fold_vocabulary(connectors)
    titles = fold_vocabulary(title_prefixes) | ranks_n
    found: set[str] = set()
    after_connector = False
    for token in fold_tokens(re.sub(r"['’]", "' ", name)):
        if token in connectors_n:
            after_connector = True
        elif token in titles:
            after_connector = False
            found.update({token} & ranks_n)
        else:
            return frozenset(found) if after_connector else frozenset()
    return frozenset()


def has_conflicting_land_rank(
    name1: str,
    name2: str,
    ranks: frozenset[str],
    connectors: frozenset[str],
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
) -> bool:
    """Block merge of two titles of a place that share no rank ("King of Ev" /
    "Prince of Ev"): only the rank tells the two people apart."""
    r1 = _land_ranks(name1, ranks, connectors, title_prefixes)
    r2 = _land_ranks(name2, ranks, connectors, title_prefixes)
    return bool(r1 and r2) and r1.isdisjoint(r2)


def _land_name(
    name: str,
    country_words: frozenset[str],
    connectors: frozenset[str],
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
) -> tuple[str, ...]:
    """Return the name a land carries after its generic word ("Land of Ev",
    "le Royaume d'Ev" -> ("ev",)); empty when the name opens with no such word."""
    tokens = fold_tokens(re.sub(r"['’]", "' ", name))
    titles = fold_vocabulary(title_prefixes)
    while tokens and tokens[0] in titles:
        tokens = tokens[1:]
    if len(tokens) > 2 and tokens[0] in fold_vocabulary(country_words) and tokens[1] in fold_vocabulary(connectors):
        return tuple(tokens[2:])
    return ()


# A bare word or an initial: trailing punctuation or a possessive ends the name.
_GIVEN_NAME_RE = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*|[^\W\d_]\.")
_ELISION_RE = re.compile(r"([^\W\d_]+)['’](?=[^\W\d_])")
_QUOTES = "\"'“”‘’«»"


def find_joint_honorific_surnames(
    text: str,
    connectors: frozenset[str],
    masculine_titles: frozenset[str] = MASCULINE_TITLES,
    feminine_titles: frozenset[str] = FEMININE_TITLES,
    name_connectors: frozenset[str] = frozenset(),
) -> dict[str, tuple[str, str]]:
    """Folded surnames the text introduces as a couple ("M. et Mme Loiseau",
    "Mr. and Mrs. Beaver"): two opposite-gender titles joined by a connector,
    each mapped to the (husband, wife) names the introduction gives them
    ("M. Loiseau", "Mme Loiseau"). A name connector may precede the second
    title and the surname ("le comte et la comtesse de Bréville"), and given
    names may precede the surname ("la comtesse Hubert de Bréville",
    "Mr. and Mrs. John Smith"); they are left out of the spouses' names."""
    masculine, feminine = fold_vocabulary(masculine_titles), fold_vocabulary(feminine_titles)
    connectors, particles = fold_vocabulary(connectors), fold_vocabulary(name_connectors)
    tokens: list[tuple[str, str]] = []
    breaks: set[int] = set()  # tokens followed by a line break or a lone dash
    for line in text.splitlines():
        for raw in line.split():
            if folded := fold_tokens(raw):
                tokens.append((folded[0], raw))
            else:
                breaks.add(len(tokens) - 1)
        breaks.add(len(tokens) - 1)

    def skip_particles(j: int) -> int:
        while j < len(tokens) and tokens[j][0] in particles:
            j += 1
        return j

    def opens_name(k: int) -> bool:
        raw = tokens[k][1]
        elided = _ELISION_RE.match(raw)
        return raw[0].isupper() or bool(elided and elided[1] in particles and raw[elided.end()].isupper())

    def is_given_name(k: int) -> bool:
        raw = tokens[k][1]
        return k not in breaks and raw[0].isupper() and _GIVEN_NAME_RE.fullmatch(raw) is not None

    def name_span(start: int) -> tuple[int, int]:
        """(first token to print, surname token) of the name at ``start``."""
        k = skip_particles(start)
        if k > start:
            return start, k
        while k < len(tokens) and is_given_name(k):
            nxt = k + 1
            while nxt < len(tokens) and nxt not in breaks and tokens[nxt][0] in particles - connectors:
                nxt += 1
            if nxt >= len(tokens) or not opens_name(nxt):
                break
            if tokens[k][0] in titled and tokens[nxt][0] not in titled:
                break
            crossed_particle = nxt > k + 1
            start, k = k + 1, nxt
            if crossed_particle:
                break
        return start, k

    # Names the text gives straight after a title: "M. Dupont" keeps "M. et Mme
    # Dupont de Paris" from reading as a couple named Paris.
    titled: set[str] = set()
    unextended: set[str] = set()
    for i in range(len(tokens) - 1):
        if tokens[i][0] in masculine | feminine:
            start, k = name_span(i + 1)
            if start == i + 1 and k < len(tokens):
                unextended.add(tokens[k][0])
    titled = unextended

    found: dict[str, tuple[str, str]] = {}
    for i in range(len(tokens) - 1):
        a, conj = tokens[i][0], tokens[i + 1][0]
        if conj not in connectors:
            continue
        j = skip_particles(i + 2)
        if j >= len(tokens):
            continue
        b = tokens[j][0]
        if a in masculine and b in feminine:
            husband, wife = tokens[i][1], tokens[j][1]
        elif a in feminine and b in masculine:
            husband, wife = tokens[j][1], tokens[i][1]
        else:
            continue
        start, k = name_span(j + 1)
        if k < len(tokens) and opens_name(k):
            name = " ".join(raw for _, raw in tokens[start:k + 1]).rstrip(",.;:!?)" + _QUOTES)
            husband, wife = husband.lstrip(_QUOTES), wife.lstrip(_QUOTES)
            found.setdefault(
                tokens[k][0],
                (f"{husband[:1].upper()}{husband[1:]} {name}", f"{wife[:1].upper()}{wife[1:]} {name}"),
            )
    return found


SHORT_WORD_MAX = 8


def is_single_given_name(tokens: list[str]) -> bool:
    """True if it's just a first name (1 short token). These are ambiguous."""
    return len(tokens) == 1 and len(tokens[0]) <= SHORT_WORD_MAX


def extract_surname_and_firstname(name: str, title_prefixes: frozenset[str] = TITLE_PREFIXES) -> tuple[str, list[str]]:
    """
    Extract (surname, first_names) from a name after title stripping.
    Convention: last token = surname, all preceding tokens = first names.
    """
    tokens = tokenize_name(name, title_prefixes)
    if not tokens:
        return "", []
    if len(tokens) == 1:
        return tokens[0], []
    return tokens[-1], tokens[:-1]


# --- Similarity algorithms ---

def jaro_similarity(s1: str, s2: str) -> float:
    if s1 == s2:
        return 1.0
    len1, len2 = len(s1), len(s2)
    if len1 == 0 or len2 == 0:
        return 0.0

    match_distance = max(len1, len2) // 2 - 1
    s1_matches = [False] * len1
    s2_matches = [False] * len2
    matches = 0
    transpositions = 0

    for i in range(len1):
        start = max(0, i - match_distance)
        end = min(i + match_distance + 1, len2)
        for j in range(start, end):
            if s2_matches[j] or s1[i] != s2[j]:
                continue
            s1_matches[i] = True
            s2_matches[j] = True
            matches += 1
            break

    if matches == 0:
        return 0.0

    k = 0
    for i in range(len1):
        if not s1_matches[i]:
            continue
        while not s2_matches[k]:
            k += 1
        if s1[i] != s2[k]:
            transpositions += 1
        k += 1

    return (
        matches / len1 + matches / len2 + (matches - transpositions / 2) / matches
    ) / 3


def jaro_winkler(s1: str, s2: str, p: float = 0.1) -> float:
    jaro = jaro_similarity(s1, s2)
    prefix = sum(
        1 for i in range(min(4, len(s1), len(s2))) if s1[i] == s2[i]
    )
    return jaro + prefix * p * (1 - jaro)


# --- Matching rules ---

def should_cluster_tokens(name1: str, name2: str, title_prefixes: frozenset[str] = TITLE_PREFIXES) -> bool:
    """Token-based matching: subset detection with title stripping."""
    t1 = tokenize_name(name1, title_prefixes)
    t2 = tokenize_name(name2, title_prefixes)
    if not t1 or not t2:
        return False

    s1, s2 = set(t1), set(t2)

    # Exact match after stripping titles
    if s1 == s2:
        return True

    # Subset match: one name is contained in the other
    if s1.issubset(s2) or s2.issubset(s1):
        # A bare title/role only matches exactly, never as a subset (STU-636):
        # "Queen" must not absorb "Red Queen" / "White Queen". The determiner
        # variant "The Queen" still merges — it hits the exact branch above.
        smaller = t1 if len(s1) <= len(s2) else t2
        if len(smaller) == 1 and smaller[0] in fold_vocabulary(title_prefixes):
            return False
        # Safety: single given names don't match each other
        if is_single_given_name(t1) and is_single_given_name(t2):
            return False
        return True

    # Shared token when one side is simple (family name only)
    if s1 & s2 and (len(s1) == 1 or len(s2) == 1):
        if is_single_given_name(t1) and is_single_given_name(t2):
            return False
        return True

    return False


def _differ_by_short_word(t1: list[str], t2: list[str]) -> bool:
    """True when two multi-word names hold, at the same place, two short words that
    are not spellings of each other: the shared words alone carry the full-name
    score ("Land of Ev" / "Land of Oz" is 0.92)."""
    return len(t1) == len(t2) > 1 and any(
        max(len(a), len(b)) <= SHORT_WORD_MAX and jaro_winkler(a, b) < JW_THRESHOLD
        for a, b in zip(t1, t2)
    )


def should_cluster_jw(name1: str, name2: str, title_prefixes: frozenset[str] = TITLE_PREFIXES) -> bool:
    """Jaro-Winkler on normalized full names (orthographic variants)."""
    t1 = tokenize_name(name1, title_prefixes)
    t2 = tokenize_name(name2, title_prefixes)
    # Same safety as token path: single given names don't match each other
    if is_single_given_name(t1) and is_single_given_name(t2):
        return False
    if _differ_by_short_word(t1, t2):
        return False
    n1, n2 = " ".join(t1), " ".join(t2)
    if not n1 or not n2:
        return False
    # Only match if names are roughly the same length (avoids "Mar" matching "Martín")
    if abs(len(n1) - len(n2)) > 3:
        return False
    return jaro_winkler(n1, n2) >= JW_THRESHOLD


def is_place_titled_toponym(
    place_name: str,
    person_name: str,
    connectors: frozenset[str],
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
) -> bool:
    """STU-473 cross-type guard: True when `place_name` is a toponym embedded in
    `person_name` right after a name connector — a relational title referring to
    a place ("King of Adarlan"), not the place itself.

    Only fires on the connector-preceded position, so a bare trailing surname
    ("Arobynn Hamel", "Captain Chaol Westfall") does NOT match and still merges.
    Empty `connectors` (unknown language) → never fires."""
    if not connectors:
        return False
    # Unstripped: a connector like French `de` is also a strippable determiner (STU-2284).
    person_tokens = fold_tokens(re.sub(r"['’]", "' ", person_name))
    place_tokens = set(tokenize_name(place_name, title_prefixes))
    connectors_n = fold_vocabulary(connectors)
    if not place_tokens:
        return False
    for i in range(1, len(person_tokens)):
        if person_tokens[i] in place_tokens and person_tokens[i - 1] in connectors_n:
            return True
    return False


def cross_type_union_blocked(
    type_a: str,
    mention_a: str,
    type_b: str,
    mention_b: str,
    connectors: frozenset[str],
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
) -> bool:
    """Block a PLACE↔PERSON union when the PLACE is only a toponym inside the
    PERSON's relational title (see `is_place_titled_toponym`)."""
    if {type_a, type_b} != {"PERSON", "PLACE"}:
        return False
    if type_a == "PLACE":
        place_m, person_m = mention_a, mention_b
    else:
        place_m, person_m = mention_b, mention_a
    return is_place_titled_toponym(place_m, person_m, connectors, title_prefixes)


def should_cluster(
    name1: str,
    name2: str,
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
    masculine_titles: frozenset[str] = MASCULINE_TITLES,
    feminine_titles: frozenset[str] = FEMININE_TITLES,
    ranks: frozenset[str] = frozenset(),
    name_connectors: frozenset[str] = frozenset(),
    country_words: frozenset[str] = frozenset(),
) -> bool:
    """Combined matching with pre-filter rules for obvious wrong merges."""
    # Rule 1: conflicting gender titles → definitely different people
    if has_conflicting_gender_title(name1, name2, title_prefixes, masculine_titles, feminine_titles):
        return False
    if has_conflicting_land_rank(name1, name2, ranks, name_connectors, title_prefixes):
        return False
    land = _land_name(name1, country_words, name_connectors, title_prefixes)
    if land and land == _land_name(name2, country_words, name_connectors, title_prefixes):
        return True
    return should_cluster_tokens(name1, name2, title_prefixes) or should_cluster_jw(name1, name2, title_prefixes)


def _entity_weight(entity: dict) -> int:
    """Weight entity evidence by mention_count, falling back to raw mention volume."""
    mention_count = entity.get("mention_count")
    if isinstance(mention_count, int) and mention_count > 0:
        return mention_count
    return len(entity.get("raw_mentions", []))


def _resolve_cluster_type(member_ids: list[str], entities: dict) -> str:
    """Pick one deterministic type for a cluster from member evidence."""
    weights: dict[str, int] = defaultdict(int)
    for eid in member_ids:
        entity = entities[eid]
        entity_type = entity.get("type", "OTHER")
        weights[entity_type] += _entity_weight(entity)

    def sort_key(item: tuple[str, int]) -> tuple[int, int]:
        entity_type, weight = item
        try:
            precedence = -TYPE_PRECEDENCE.index(entity_type)
        except ValueError:
            precedence = -len(TYPE_PRECEDENCE)
        return (weight, precedence)

    return max(weights.items(), key=sort_key)[0] if weights else "OTHER"


# --- Union-Find clustering ---

def build_clusters(
    entities: dict,
    language: str | None = None,
    seed: dict | None = None,
    book_text: str = "",
    role_words: frozenset[str] = frozenset(),
) -> tuple[list[dict], dict]:
    """
    Cluster entities by name similarity using Union-Find.
    Transitive closure: if A~B and B~C, then {A,B,C} are one cluster.

    seed (STU-485): normalized surface → series-registry EntityRecord
    (``Registry.seed_table()``). Entities whose mentions are known aliases of
    the same series entity are pre-unioned — tome N starts from identities
    already established in tomes 1..N-1, regardless of name similarity.

    book_text (STU-781): the book's prose, read for couples introduced jointly
    ("M. et Mme Loiseau"), whose untitled spouse must not fold into the titled one.
    Read too for the titles ``role_words`` does not list (STU-2276).

    Returns: (clusters_list, unclustered_entities)
    """
    title_prefixes = load_title_prefixes(language)
    name_connectors = load_name_connectors(language)
    masculine_titles = load_masculine_titles(language)
    feminine_titles = load_feminine_titles(language)
    ranks = load_ranks(language)
    country_words = load_country_words(language)
    parent = {eid: eid for eid in entities}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]  # path compression
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    if seed:
        _apply_seed_unions(
            entities, seed, union, name_connectors, title_prefixes,
            load_determiners(language),
        )

    # Compare all entity pairs via their mentions
    entity_ids = list(entities.keys())
    for i in range(len(entity_ids)):
        for j in range(i + 1, len(entity_ids)):
            ei, ej = entity_ids[i], entity_ids[j]
            ti, tj = entities[ei].get("type", "OTHER"), entities[ej].get("type", "OTHER")
            matched = False
            for mi in entities[ei]["raw_mentions"]:
                if matched:
                    break
                for mj in entities[ej]["raw_mentions"]:
                    if not should_cluster(
                        mi, mj,
                        title_prefixes=title_prefixes,
                        masculine_titles=masculine_titles,
                        feminine_titles=feminine_titles,
                        ranks=ranks,
                        name_connectors=name_connectors,
                        country_words=country_words,
                    ):
                        continue
                    # STU-473: don't let a PLACE fold into a PERSON's titled
                    # toponym ("Adarlan" into "King of Adarlan"). Keep scanning —
                    # another mention pair may legitimately match.
                    if cross_type_union_blocked(ti, mi, tj, mj, name_connectors, title_prefixes):
                        continue
                    union(ei, ej)
                    matched = True
                    break

    # Collect clusters
    raw_clusters = defaultdict(list)
    for eid in entity_ids:
        raw_clusters[find(eid)].append(eid)

    # Format output
    clusters_list = []
    unclustered = {}
    cluster_counter = 0

    for _root, members in sorted(raw_clusters.items(), key=lambda x: -len(x[1])):
        if len(members) == 1:
            # Single entity — unclustered
            eid = members[0]
            unclustered[eid] = entities[eid]
        else:
            cluster_counter += 1
            # Collect all mentions and find earliest first_seen
            all_mentions = []
            first_seen_chapters = []
            entity_type = _resolve_cluster_type(members, entities)
            total_mentions = 0

            for eid in members:
                all_mentions.extend(entities[eid]["raw_mentions"])
                fs = entities[eid].get("first_seen", "")
                if fs:
                    first_seen_chapters.append(fs)
                entity = entities[eid]
                total_mentions += _entity_weight(entity)

            canonical = max(all_mentions, key=lambda m: _canonical_score(m, title_prefixes))

            clusters_list.append({
                "cluster_id": f"cluster_{cluster_counter:03d}",
                "type": entity_type,
                "canonical_candidate": canonical,
                "all_mentions": sorted(set(all_mentions), key=len, reverse=True),
                "entity_ids": members,
                "first_seen": min(first_seen_chapters) if first_seen_chapters else "",
                "entity_count": len(members),
                "total_mentions": total_mentions,
            })

    # Rule 2 post-processing: split clusters with conflicting first names
    # Without the ranks: "the King and Queen Lucy" introduces no couple named Lucy.
    couples = find_joint_honorific_surnames(
        book_text, _extend_from_lang(frozenset(), "coordination_connectors", language),
        _extend_from_lang(MASCULINE_TITLES, "masculine_titles", language),
        _extend_from_lang(FEMININE_TITLES, "feminine_titles", language),
        name_connectors,
    ) if book_text else {}
    clusters_list, unclustered = split_conflicting_first_names(
        clusters_list, unclustered, entities, title_prefixes, masculine_titles, feminine_titles,
        couples, country_words, name_connectors,
    )
    for cluster in clusters_list:
        surfaces = {m for eid in cluster["entity_ids"] for m in entities[eid].get("raw_mentions", [])}
        # A couple split names a spouse by a surface no entity carries ("M. Loiseau", STU-781).
        if cluster["type"] == "PERSON" and cluster["canonical_candidate"] in surfaces:
            cluster["canonical_candidate"] = _pick_canonical(
                cluster["all_mentions"],
                _surface_weights(cluster["entity_ids"], entities, book_text),
                title_prefixes,
            )
    _prefer_proper_names(
        clusters_list, entities, role_words, load_determiners(language), book_text, title_prefixes
    )
    _prefer_frequent_land_name(clusters_list, entities, country_words, name_connectors, title_prefixes)
    clusters_list.sort(key=lambda c: c["total_mentions"], reverse=True)
    return clusters_list, unclustered


def _prefer_proper_names(
    clusters: list[dict],
    entities: dict,
    role_words: frozenset[str],
    determiners: tuple[str, ...],
    book_text: str,
    title_prefixes: frozenset[str],
) -> None:
    """Rename a PERSON cluster that took a bare title over a proper name it holds
    (STU-739's rule, STU-2276)."""
    text = book_text.lower()

    def is_title(name: str) -> bool:
        if is_bare_role(name, role_words, determiners):
            return True
        # One word only: "Dodger" inside "the Artful Dodger" follows no "the", so
        # testing both would demote the fuller name and keep the bare noun.
        # An honorific is no proper name: "Mr. Wizard" is the Wizard (STU-2300).
        tokens = canonical_tokens(name, title_prefixes)
        return len(tokens) == 1 and takes_definite_article(tokens[0], text)

    for cluster in clusters:
        if cluster["type"] != "PERSON" or not is_title(cluster["canonical_candidate"]):
            continue
        proper = [m for m in cluster["all_mentions"] if not is_title(m)]
        if proper:
            cluster["canonical_candidate"] = _pick_canonical(
                proper, _surface_weights(cluster["entity_ids"], entities, book_text), title_prefixes
            )


def _prefer_frequent_land_name(
    clusters: list[dict],
    entities: dict,
    country_words: frozenset[str],
    connectors: frozenset[str],
    title_prefixes: frozenset[str],
) -> None:
    """Name a land by the form the book uses most ("Land of Ev" over a rarer
    "Kingdom of Ev"), not the longest."""
    for cluster in clusters:
        land = _land_name(cluster["canonical_candidate"], country_words, connectors, title_prefixes)
        if not land:
            continue
        weight: dict[str, int] = defaultdict(int)
        for eid in cluster["entity_ids"]:
            # An entity's weight is its whole count, so it backs one form, not each it holds.
            form = next(
                (
                    m
                    for m in entities[eid].get("raw_mentions", [])
                    if _land_name(m, country_words, connectors, title_prefixes) == land
                ),
                None,
            )
            if form:
                weight[form] += _entity_weight(entities[eid])
        cluster["canonical_candidate"] = max(
            weight, key=lambda m: (weight[m], _canonical_score(m, title_prefixes), m)
        )


def _apply_seed_unions(
    entities: dict,
    seed: dict,
    union,
    name_connectors: frozenset[str],
    title_prefixes: frozenset[str],
    determiners: tuple[str, ...] = (),
) -> None:
    """Pre-union entities that surface known aliases of one series entity
    (STU-485 seeding). The STU-473 cross-type guard still applies between the
    matched surfaces, so a PLACE toponym never folds into a PERSON title.

    Lookup is on the same key the table was built with (``Registry.match_key``,
    STU-742) — a surface differing from the series alias by case, punctuation or
    a leading article still finds its record."""
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)  # series id → [(eid, surface)]
    for eid, entity in entities.items():
        for mention in entity.get("raw_mentions", []):
            record = seed.get(canonical_key(mention, determiners))
            if record is not None:
                groups[record.entity_id].append((eid, mention))

    for members in groups.values():
        anchor_eid, anchor_mention = members[0]
        anchor_type = entities[anchor_eid].get("type", "OTHER")
        for eid, mention in members[1:]:
            if eid == anchor_eid:
                continue
            etype = entities[eid].get("type", "OTHER")
            if cross_type_union_blocked(
                anchor_type, anchor_mention, etype, mention, name_connectors, title_prefixes
            ):
                continue
            union(anchor_eid, eid)


def _make_cluster(
    cluster_id: str,
    eids: list[str],
    entities: dict,
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
) -> dict:
    """Build a cluster dict from a list of entity IDs."""
    if not eids:
        raise ValueError(f"Cannot create cluster {cluster_id} with empty entity list")
    all_mentions = []
    first_seen_chapters = []
    total_mentions = 0
    entity_type = _resolve_cluster_type(eids, entities) if eids else "OTHER"

    for eid in eids:
        entity = entities[eid]
        all_mentions.extend(entity.get("raw_mentions", []))
        fs = entity.get("first_seen", "")
        if fs:
            first_seen_chapters.append(fs)
        total_mentions += _entity_weight(entity)

    canonical = (
        max(all_mentions, key=lambda m: _canonical_score(m, title_prefixes))
        if all_mentions else eids[0]
    )

    return {
        "cluster_id": cluster_id,
        "type": entity_type,
        "canonical_candidate": canonical,
        "all_mentions": sorted(set(all_mentions), key=len, reverse=True),
        "entity_ids": eids,
        "first_seen": min(first_seen_chapters) if first_seen_chapters else "",
        "entity_count": len(eids),
        "total_mentions": total_mentions,
    }


def split_conflicting_first_names(
    clusters: list[dict],
    unclustered: dict,
    entities: dict,
    title_prefixes: frozenset[str] = TITLE_PREFIXES,
    masculine_titles: frozenset[str] = MASCULINE_TITLES,
    feminine_titles: frozenset[str] = FEMININE_TITLES,
    couples: dict[str, tuple[str, str]] | None = None,
    country_words: frozenset[str] = frozenset(),
    name_connectors: frozenset[str] = frozenset(),
) -> tuple[list[dict], dict]:
    """
    Rule 2 post-processing: split clusters where multiple full-name entities
    share a surname but have incompatible first names, or where bare-surname
    entities have conflicting gender titles (e.g. Mme Vidal vs M. Vidal both
    transitively merged via bare "Vidal").

    Strategy:
    - For each multi-entity cluster, group full-name entities by (surname, first_name_set).
    - If there are 2+ distinct first-name groups for the same surname → split.
    - Bare-surname entities (no first name) with no gender title go into the most
      populated first-name group.
    - Bare-surname entities WITH gender titles are assigned to their gender group
      (feminine together, masculine together); if a cluster has mixed-gender
      bare-surname entities with no full-name disambiguator, they are split by gender.
    - A surname in `couples` (introduced jointly, "M. et Mme Loiseau") whose
      cluster has bare-surname entities titled for one gender only splits the
      untitled ones off as the other spouse (STU-781).
    - An untitled single PERSON with a `couples` surname (nothing clustered
      with it, so no titled spouse exists) becomes both spouses, named as the
      joint introduction names them (STU-2253: spaCy yields only bare "Bréville"
      for "le comte et la comtesse de Bréville"). Both keep its source id; the
      bare surname goes to the husband, like the neutrals of the gender split.
    - If it's a tie, log a warning to stderr.
    - New sub-clusters get reassigned cluster_ids.
    """
    masculine_titles, feminine_titles = fold_vocabulary(masculine_titles), fold_vocabulary(feminine_titles)
    couples = couples or {}
    new_clusters = []
    cluster_counter = [0]

    def next_cluster_id() -> str:
        cluster_counter[0] += 1
        return f"cluster_{cluster_counter[0]:03d}"

    pending = list(clusters)
    while pending:
        cluster = pending.pop(0)
        if cluster["entity_count"] < 2:
            new_clusters.append(cluster)
            continue

        # Group entities: full-name (has first name) vs bare-surname (surname only)
        # For bare-surname entities, also track their gender from title prefix
        by_surname: dict[str, list[tuple[frozenset, str]]] = {}
        # bare_surname: list of (eid, gender_group) where gender_group is
        # "masc", "fem", or "neutral"
        bare_surname_eids: list[tuple[str, str]] = []
        bare_surnames: set[str] = set()

        for eid in cluster["entity_ids"]:
            mention = entities[eid]["raw_mentions"][0] if entities[eid].get("raw_mentions") else eid
            surname, firsts = extract_surname_and_firstname(mention, title_prefixes)
            # "Land" and "Kingdom" of Ev are no two first names of an "Ev" (STU-2294).
            if _land_name(mention, country_words, name_connectors, title_prefixes):
                firsts = []
            if not surname or not firsts:
                # Determine gender from title prefix
                titles = extract_leading_titles(mention, title_prefixes)
                if titles & masculine_titles:
                    gender = "masc"
                elif titles & feminine_titles:
                    gender = "fem"
                else:
                    gender = "neutral"
                bare_surname_eids.append((eid, gender))
                bare_surnames.add(surname)
                continue
            by_surname.setdefault(surname, []).append((frozenset(firsts), eid))

        # Check for conflict: same surname, 2+ distinct first-name groups
        split_happened = False
        conflicting_surname = None
        for surname, entries in by_surname.items():
            distinct_groups: dict[frozenset, list[str]] = {}
            for firsts_set, eid in entries:
                distinct_groups.setdefault(firsts_set, []).append(eid)

            if len(distinct_groups) < 2:
                continue  # no conflict for this surname

            split_happened = True
            conflicting_surname = surname
            sorted_groups = sorted(distinct_groups.items(), key=lambda x: -len(x[1]))

            # A bare given name joins the one group it names ("Aureliano"); one
            # naming no group or several stays alone ("Ursula"). Only the bare
            # surname itself goes to the largest group.
            to_largest = []
            for eid, _gender in bare_surname_eids:
                mention = entities[eid]["raw_mentions"][0] if entities[eid].get("raw_mentions") else eid
                tokens = set(tokenize_name(mention, title_prefixes))
                named = [eids for firsts_set, eids in sorted_groups if tokens & firsts_set]
                if len(named) == 1:
                    named[0].append(eid)
                elif surname in tokens and not named:
                    to_largest.append(eid)
                else:
                    new_clusters.append(_make_cluster(next_cluster_id(), [eid], entities, title_prefixes))
            if to_largest:
                if len(sorted_groups) >= 2 and len(sorted_groups[0][1]) == len(sorted_groups[1][1]):
                    print(
                        f"Warning: ambiguous bare-surname cluster for '{surname}' "
                        f"— cannot deterministically assign to first-name group, "
                        f"logging for LLM resolution",
                        file=sys.stderr,
                    )
                sorted_groups[0][1].extend(to_largest)

            for _firsts_set, eids in sorted_groups:
                new_clusters.append(_make_cluster(next_cluster_id(), eids, entities, title_prefixes))

            break  # handle one surname conflict per cluster

        # Emit orphaned entities from other (non-conflicting) surnames
        if split_happened:
            for other_surname, other_entries in by_surname.items():
                if other_surname == conflicting_surname:
                    continue
                orphan_eids = [eid for _, eid in other_entries]
                if orphan_eids:
                    pending.append(_make_cluster(next_cluster_id(), orphan_eids, entities, title_prefixes))

        if not split_happened:
            # Check for gender conflict among bare-surname entities when no
            # full-name conflict was detected (e.g. "Mme Vidal" + "M. Vidal" +
            # "Vidal" all merged transitively).
            masc_eids = [eid for eid, g in bare_surname_eids if g == "masc"]
            fem_eids = [eid for eid, g in bare_surname_eids if g == "fem"]
            neutral_eids = [eid for eid, g in bare_surname_eids if g == "neutral"]
            full_name_eids = [eid for entries in by_surname.values() for _, eid in entries]

            if masc_eids and fem_eids:
                # Split by gender: masculine group gets full-name entities and neutrals
                # (best guess: a bare "Vidal" is more likely the main male character)
                if neutral_eids:
                    print(
                        f"Warning: assigning {len(neutral_eids)} neutral bare-surname entities "
                        f"to masculine group by default — may need LLM resolution",
                        file=sys.stderr,
                    )
                masc_group = masc_eids + full_name_eids + neutral_eids
                fem_group = fem_eids
                split_happened = True
                new_clusters.append(_make_cluster(next_cluster_id(), masc_group, entities, title_prefixes))
                new_clusters.append(_make_cluster(next_cluster_id(), fem_group, entities, title_prefixes))
            elif (
                neutral_eids and not full_name_eids and bool(masc_eids) != bool(fem_eids)
                and bare_surnames & couples.keys()
            ):
                new_clusters.append(_make_cluster(next_cluster_id(), masc_eids + fem_eids, entities, title_prefixes))
                new_clusters.append(_make_cluster(next_cluster_id(), neutral_eids, entities, title_prefixes))
            else:
                # No conflict found — re-assign a fresh cluster_id for consistency
                new_clusters.append(_make_cluster(next_cluster_id(), cluster["entity_ids"], entities, title_prefixes))

    for eid, entity in list(unclustered.items()):
        mention = entity["raw_mentions"][0] if entity.get("raw_mentions") else ""
        surname, firsts = extract_surname_and_firstname(mention, title_prefixes)
        if (
            entity.get("type") != "PERSON" or firsts or surname not in couples
            or extract_leading_titles(mention, title_prefixes)
        ):
            continue
        del unclustered[eid]
        husband, wife = couples[surname]
        for name, bare in ((husband, entity["raw_mentions"]), (wife, [])):
            spouse = _make_cluster(next_cluster_id(), [eid], entities, title_prefixes)
            new_clusters.append({**spouse, "canonical_candidate": name, "all_mentions": [name, *bare]})

    return new_clusters, unclustered


# --- Test mode ---

TEST_ENTITIES = {
    "entity_001": {"type": "PERSON", "raw_mentions": ["Martín"], "first_seen": "ch01"},
    "entity_002": {"type": "PERSON", "raw_mentions": ["David Martín"], "first_seen": "ch01"},
    "entity_003": {"type": "PERSON", "raw_mentions": ["M. Martín"], "first_seen": "ch03"},
    "entity_004": {"type": "PERSON", "raw_mentions": ["Monsieur Martín"], "first_seen": "ch05"},
    "entity_005": {"type": "PERSON", "raw_mentions": ["David"], "first_seen": "ch02"},
    "entity_010": {"type": "PERSON", "raw_mentions": ["Sempere"], "first_seen": "ch02"},
    "entity_011": {"type": "PERSON", "raw_mentions": ["Sempere junior"], "first_seen": "ch04"},
    "entity_012": {"type": "PERSON", "raw_mentions": ["M. Sempere"], "first_seen": "ch03"},
    "entity_013": {"type": "PERSON", "raw_mentions": ["Daniel Sempere"], "first_seen": "ch06"},
    "entity_020": {"type": "PERSON", "raw_mentions": ["Vidal"], "first_seen": "ch01"},
    "entity_021": {"type": "PERSON", "raw_mentions": ["Pedro Vidal"], "first_seen": "ch01"},
    "entity_022": {"type": "PERSON", "raw_mentions": ["Monsieur Vidal"], "first_seen": "ch02"},
    "entity_030": {"type": "PERSON", "raw_mentions": ["Isabella"], "first_seen": "ch10"},
    "entity_031": {"type": "PERSON", "raw_mentions": ["Corelli"], "first_seen": "ch08"},
    "entity_032": {"type": "PERSON", "raw_mentions": ["Andreas Corelli"], "first_seen": "ch08"},
    "entity_040": {"type": "PLACE", "raw_mentions": ["Barcelona"], "first_seen": "ch01"},
    "entity_041": {"type": "PLACE", "raw_mentions": ["Barcelone"], "first_seen": "ch01"},
    "entity_050": {"type": "PERSON", "raw_mentions": ["Cristina"], "first_seen": "ch12"},
    "entity_051": {"type": "PERSON", "raw_mentions": ["Cristina Sagnier"], "first_seen": "ch12"},
    "entity_060": {"type": "PERSON", "raw_mentions": ["Grandes"], "first_seen": "ch15"},
    "entity_061": {"type": "PERSON", "raw_mentions": ["Víctor Grandes"], "first_seen": "ch15"},
    "entity_062": {"type": "PERSON", "raw_mentions": ["inspecteur Grandes"], "first_seen": "ch16"},
    # Noise that should stay unclustered
    "entity_070": {"type": "ORG", "raw_mentions": ["Intoxiqué"], "first_seen": "ch05"},
    "entity_071": {"type": "PERSON", "raw_mentions": ["Piquillo"], "first_seen": "ch09"},
    # STU-249: Sagnier family — Cristina (romantic interest) and Manuel (her father)
    "entity_080": {"type": "PERSON", "raw_mentions": ["Cristina Sagnier"], "first_seen": "ch12"},
    "entity_081": {"type": "PERSON", "raw_mentions": ["Manuel Sagnier"], "first_seen": "ch05"},
    "entity_082": {"type": "PERSON", "raw_mentions": ["Sagnier"], "first_seen": "ch04"},
    "entity_083": {"type": "PERSON", "raw_mentions": ["Mlle Cristina"], "first_seen": "ch13"},
    # STU-249: Vidal family — Pedro (son) and Mme Vidal (Cristina after marriage, out of scope)
    "entity_090": {"type": "PERSON", "raw_mentions": ["Mme Vidal"], "first_seen": "ch25"},
    "entity_091": {"type": "PERSON", "raw_mentions": ["M. Vidal"], "first_seen": "ch07"},
}


def run_test_mode() -> None:
    print("Running entity clustering on test data...\n", file=sys.stderr)

    clusters, unclustered = build_clusters(TEST_ENTITIES)

    print("=== CLUSTERS ===\n")
    for c in clusters:
        print(
            f"  {c['cluster_id']} [{c['type']}] "
            f"({c['entity_count']} entities, first_seen={c['first_seen']}, total_mentions={c['total_mentions']})"
        )
        print(f"    canonical: {c['canonical_candidate']}")
        print(f"    mentions:  {c['all_mentions']}")
        print()

    print(f"=== UNCLUSTERED ({len(unclustered)}) ===\n")
    for eid, entity in unclustered.items():
        print(f"  [{eid}] {entity['raw_mentions']} ({entity['type']})")

    total = len(TEST_ENTITIES)
    output_count = len(clusters) + len(unclustered)
    print(f"\n=== STATS ===")
    print(f"  Input entities:    {total}")
    print(f"  Output clusters:   {len(clusters)}")
    print(f"  Unclustered:       {len(unclustered)}")
    print(f"  Total output:      {output_count}")
    print(f"  Reduction:         {100 - 100 * output_count // total}%")


# --- Studio pipeline interface ---

def _find_latest_extraction_file(book_yaml: str | None = None) -> Path | None:
    """Find the latest extraction JSONL file either in CWD or a book processing dir."""
    import glob

    if book_yaml:
        processing_dir = book_paths_from_yaml(book_yaml).processing
        pattern = str(processing_dir / "extraction-*.jsonl")
    else:
        pattern = "extraction-*.jsonl"

    jsonl_files = sorted(glob.glob(pattern), reverse=True)
    if not jsonl_files:
        return None

    return Path(jsonl_files[0])


def _book_inputs(ctx: dict) -> dict:
    """build_clusters' book-derived kwargs from a book yaml, shared by the stage and live mode."""
    from wiki_creator.lang import infer_language
    spacy_model = ctx.get("spacy_model", "")
    language = ctx.get("language") or (infer_language(spacy_model) if spacy_model else None)

    # Series seeding (STU-485): known aliases from tomes 1..N-1 pre-link this
    # tome's mentions. Absent file_path / series registry ⇒ unseeded (tome 1,
    # unit tests, pre-multi-tome pipelines).
    seed = {}
    book_text = ""
    role_words = load_role_words(ctx, language)
    file_path = ctx.get("file_path")
    if file_path:
        paths = book_paths_from_epub(file_path)
        book_text = full_text(load_chapters(paths.processing))
        seed = Registry.load_seed_table(
            paths.series_registry, load_determiners(language),
            book_id=paths.processing.name, roles=role_words,
            confirmed=series_aliases(paths.series_canon),
        )
        if seed:
            print(
                f"[entity-clustering] series seeding active: {len(seed)} known surfaces",
                file=sys.stderr,
            )
    return {"language": language, "seed": seed, "book_text": book_text, "role_words": role_words}


def run_live_mode(*, book_yaml: str | None = None) -> None:
    """Live mode: read the latest extraction-*.jsonl and run clustering on real data."""
    latest = _find_latest_extraction_file(book_yaml)
    if latest is None:
        print(
            "No extraction-*.jsonl file found. Run make test-extraction first"
            " (or pass --book <path/to/book.yaml>).",
            file=sys.stderr,
        )
        sys.exit(1)

    print(f"Reading {latest}...\n", file=sys.stderr)

    entities = {}
    with open(latest, encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            mention_count = sum(len(v) for v in e.get("mentions_by_chapter", {}).values())
            entities[e["id"]] = {
                "type": e["type"],
                "raw_mentions": e["raw_mentions"],
                "first_seen": e.get("first_seen", ""),
                "mention_count": mention_count or len(e.get("raw_mentions", [])),
            }

    ctx = {}
    if book_yaml:
        import yaml as _yaml
        ctx = _yaml.safe_load(Path(book_yaml).read_text(encoding="utf-8")) or {}
    clusters, unclustered = build_clusters(entities, **_book_inputs(ctx))
    all_clusters = sorted(clusters + [
        {
            "cluster_id": f"single_{eid}",
            "type": entity.get("type", "OTHER"),
            "canonical_candidate": _single_canonical(entity, eid),
            "all_mentions": entity.get("raw_mentions", []),
            "entity_ids": [eid],
            "entity_count": 1,
            "first_seen": entity.get("first_seen", ""),
            "total_mentions": entity.get("mention_count", len(entity.get("raw_mentions", []))),
        }
        for eid, entity in unclustered.items()
    ], key=lambda c: c["total_mentions"], reverse=True)

    total = len(entities)
    output_count = len(all_clusters)
    multi = [c for c in all_clusters if c["entity_count"] > 1]

    print(f"=== LIVE CLUSTERING — {latest} ===\n")
    print(f"Top 20 clusters (multi-entity, by total_mentions):\n")
    for c in multi[:20]:
        print(
            f"  {c['cluster_id']} [{c['type']}] "
            f"{c['entity_count']}→1  {c['total_mentions']} mentions  {c['canonical_candidate']}"
        )
        print(f"    {c['all_mentions']}")
        print()

    print(f"=== STATS ===")
    print(f"  Input entities:    {total}")
    print(f"  Multi-clusters:    {len(multi)}")
    print(f"  Unclustered:       {len(all_clusters) - len(multi)}")
    print(f"  Total output:      {output_count}")
    print(f"  Reduction:         {100 - 100 * output_count // total if total else 0}%")


def main() -> None:
    args = sys.argv[1:]

    if "--test" in sys.argv:
        run_test_mode()
        return

    if "--live" in args:
        book_yaml = None
        if "--book" in args:
            idx = args.index("--book")
            book_yaml = args[idx + 1]
        run_live_mode(book_yaml=book_yaml)
        return

    payload = json.load(sys.stdin)

    # Get entities from previous stage output
    prev_outputs = payload.get("previous_outputs", {})
    extraction_output = prev_outputs.get("entity-extraction", {})
    entities = extraction_output.get("entities_for_resolution", {})

    if not entities:
        json.dump({"error": "missing entities_for_resolution in previous stage output"}, sys.stdout)
        sys.exit(1)

    import yaml as _yaml
    ctx = _yaml.safe_load(payload.get("additional_context", "") or "") or {}
    clusters, unclustered = build_clusters(entities, **_book_inputs(ctx))

    total = len(entities)

    single_clusters = [
        {
            "cluster_id": f"single_{eid}",
            "type": entity.get("type", "OTHER"),
            "canonical_candidate": _single_canonical(entity, eid),
            "all_mentions": entity.get("raw_mentions", []),
            "entity_ids": [eid],
            "entity_count": 1,
            "first_seen": entity.get("first_seen", ""),
            "total_mentions": entity.get(
                "mention_count", len(entity.get("raw_mentions", []))
            ),
        }
        for eid, entity in unclustered.items()
    ]
    all_clusters = sorted(clusters + single_clusters, key=lambda c: c["total_mentions"], reverse=True)

    result = {
        "clusters": all_clusters,
        "stats": {
            "input_entities": total,
            "output_clusters": len(clusters),
            "unclustered_wrapped": len(unclustered),
            "total_items": len(all_clusters),
            "reduction_pct": 100 - 100 * len(all_clusters) // total if total > 0 else 0,
        },
    }

    if result["stats"]["reduction_pct"] == 0 and result["stats"]["input_entities"] > 10:
        print(
            f"Warning: reduction_pct=0 with {result['stats']['input_entities']} input entities — "
            "no clustering occurred, check clustering thresholds",
            file=sys.stderr,
        )

    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
