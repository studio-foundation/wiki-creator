#!/usr/bin/env python3
"""
Stage: Entity Classification (STU-231)
Computes total_mentions + chapters_present per entity, then assigns importance tiers.

Pipeline position:
  ... → relationship-extraction → **entity-classification** → wiki-generation

Input (via Studio context):
  previous_outputs.relationship-extraction:
    { "entities": [{canonical_name, type, aliases, source_ids, relevant}],
      "relationships": [...], "stats": {...}, "narrator": ... }
  additional_context: YAML string (book.input.yaml) with "notability" key
  Files: one *_full.json per NER type declared in base.yaml (persons/places/orgs/
    events/factions), read via the taxonomy — not a hardcoded list (STU-586)

Output (stdout):
  {
    "entities": [{ ...same fields..., "total_mentions": int, "chapters_present": int, "importance": str }],
    "relationships": [...passthrough...],
    "stats": { "principal": int, "secondary": int, "figurant": int, "ignored": int, "strategy_used": str },
    "narrator": ...passthrough...
  }

importance values: "principal" | "secondary" | "figurant" | "ignored"

Standalone test:
  python scripts/entity_classification.py --test
"""

import json
import os
import re
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

import yaml

from wiki_creator import studio_io
from wiki_creator.canonicalize import canonical_tokens, is_person_title
from wiki_creator.chapters import is_frontmatter_chapter
from wiki_creator.entity_taxonomy import full_registry_files, resolution_types
from wiki_creator.lang import load_lang_config, infer_language
from wiki_creator.quoted_speech import is_offstage, quoted_spans_by_chapter
from wiki_creator.registry import normalize_name as _normalize_name
from wiki_creator.roster import fold_typography
from wiki_creator.types import ClassifiedBundle, ClassifiedEntity, Relationship

_VALID_TYPES = set(resolution_types())


# --- Pure functions (testable) ---

def _surface_key(text: str) -> str:
    """Normalized comparison key for a surface form (raw mention / alias).

    Casefold + strip accents (via registry.normalize_name), then drop punctuation
    so possessives and stray marks collapse: "Nehemia'" and "Nehemia" share a key.
    """
    normalized = re.sub(r"[^0-9a-z ]+", " ", _normalize_name(text))
    return re.sub(r"\s+", " ", normalized).strip()


def build_surface_index(*registries: dict) -> dict[str, list[dict]]:
    """Map surface_key(raw_mention) → registry entries carrying that surface.

    Lets a canonical entity recover *all* its mentions across un-merged
    extraction clusters (STU-474): the same person surfaces under several
    entity_ids (e.g. "Nehemia" as entity_216 and "Nehemia'" as entity_219),
    but only one lands in the entity's source_ids, so a source_id-only count
    under-reports central characters and mis-ranks them as figurants.
    """
    index: dict[str, list[dict]] = defaultdict(list)
    for reg in registries:
        for entry in (reg or {}).values():
            seen_keys: set[str] = set()
            for raw in entry.raw_mentions or []:
                key = _surface_key(raw)
                if key and key not in seen_keys:
                    seen_keys.add(key)
                    index[key].append(entry)
    return index


def _count_entry(entry, chapters: set[str]) -> int:
    """Every extracted mention: the spans are uncapped, the stored passages are
    at most 3 per chapter (STU-2282). An artifact without spans counts passages.
    """
    total = 0
    spans = entry.mention_spans_by_chapter or {}
    for ch in entry.mentions_by_chapter.keys() | spans.keys():
        n = len(spans.get(ch) or entry.mentions_by_chapter.get(ch) or [])
        total += n
        if n:
            chapters.add(ch)
    return total


def _multi_word_surfaces(entity: dict, determiners: Iterable[str]) -> set[str]:
    """The entity's names of two words or more, a leading article not counted:
    "the king" is the common noun "king", not a name.
    """
    names = [entity.get("canonical_name", ""), *entity.get("aliases", [])]
    return {
        fold_typography(name).strip()
        for name in names
        if name and len(canonical_tokens(name, determiners)) > 1
    }


def _count_in_text(surfaces: set[str], folded_texts: Mapping[str, str]) -> dict[str, int]:
    """{chapter_id: occurrences} of any surface, overlapping ones counted once."""
    if not surfaces:
        return {}
    alternatives = "|".join(
        r"\s+".join(re.escape(word) for word in surface.split())
        for surface in sorted(surfaces, key=len, reverse=True)
    )
    pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)")
    counts = {ch: len(pattern.findall(text)) for ch, text in folded_texts.items()}
    return {ch: n for ch, n in counts.items() if n}


def get_total_mentions(
    entity: dict,
    registries: Mapping[str, dict],
    surface_index: dict[str, list[dict]] | None = None,
    folded_texts: Mapping[str, str] | None = None,
    determiners: Iterable[str] = (),
) -> tuple[int, int]:
    """Return (total_mentions, chapters_present) for a resolved entity.

    Aggregates mentions across all source_ids from the matching type registry,
    plus — when ``surface_index`` is provided — every registry entry whose raw
    surface form matches the entity's canonical_name or aliases (STU-474). The
    latter recovers mentions from un-merged clusters that never made it into
    source_ids, which otherwise under-counts central characters into figurants.

    ``registries`` maps entity_type → its ``*_full.json`` mention registry; it is
    derived from the taxonomy (STU-586), so a new NER type is counted by
    construction rather than dropping to 0 behind a hardcoded four-type table.

    With ``folded_texts`` (chapter text through ``fold_typography``), a multi-word
    name is counted in the text instead: the extractor misses a lowercase epithet
    (STU-2277). The extracted count is its floor, for a name the text spells
    another way.
    """
    total = 0
    chapters: set[str] = set()
    counted: set[int] = set()
    multi_word = _multi_word_surfaces(entity, determiners) if folded_texts else set()
    multi_word_keys = {_surface_key(s) for s in multi_word}
    multi_word_extracted = 0

    def count(entry) -> None:
        nonlocal total, multi_word_extracted
        counted.add(id(entry))
        n = _count_entry(entry, chapters)
        keys = {_surface_key(raw) for raw in entry.raw_mentions or []}
        if keys and keys <= multi_word_keys:
            multi_word_extracted += n
        else:
            total += n

    for sid in entity.get("source_ids", []):
        # Primary lookup by current type, fallback across registries for retagged entities.
        entry = registries.get(entity.get("type", ""), {}).get(sid)
        if entry is None:
            for reg in registries.values():
                candidate = reg.get(sid)
                if candidate is not None:
                    entry = candidate
                    break
        if entry is not None and id(entry) not in counted:
            count(entry)

    if surface_index:
        surfaces = {_surface_key(entity.get("canonical_name", ""))}
        surfaces.update(_surface_key(a) for a in entity.get("aliases", []))
        surfaces.discard("")
        for key in surfaces:
            for entry in surface_index.get(key, []):
                if id(entry) in counted:
                    continue
                count(entry)

    in_text = _count_in_text(multi_word, folded_texts or {})
    chapters.update(in_text)
    total += max(sum(in_text.values()), multi_word_extracted)

    return total, len(chapters)


TIERS = ("principal", "secondary", "figurant")

DEFAULT_PERCENTILES: dict[str, float] = {
    "principal": 0.90,   # top 10%
    "secondary": 0.60,   # 10-40%
    "figurant": 0.10,    # 40-90%, below p10 → ignored
}
DEFAULT_MIN_ENTITIES_FOR_PERCENTILE = 4
# Better to under-score a rare entity than to award "principal" to a 3-mention place.
DEFAULT_FALLBACK_ABSOLUTE: dict[str, int] = {
    "principal": 20,
    "secondary": 10,
    "figurant": 3,
}


def _tier_spec(value: int | Mapping[str, int]) -> dict[str, int]:
    """Normalize one configured tier to {min_mentions, min_chapters}.

    An absent min_chapters means 0, i.e. the chapter gate never binds.
    """
    if isinstance(value, Mapping):
        return {
            "min_mentions": int(value.get("min_mentions", 0)),
            "min_chapters": int(value.get("min_chapters", 0)),
        }
    return {"min_mentions": int(value), "min_chapters": 0}


def _percentile(sorted_counts: list[int], p: float) -> int:
    idx = max(0, int(len(sorted_counts) * p) - 1)
    return sorted_counts[min(idx, len(sorted_counts) - 1)]


def compute_thresholds(
    mention_counts: list[tuple[str, str, int]],
    config: dict | None = None,
) -> dict[str, dict[str, dict[str, int]]]:
    """Resolve importance thresholds per entity type from the notability config.

    Args:
        mention_counts: list of (canonical_name, type, total_mentions)
        config: book YAML `notability` block; empty/None yields the defaults.

    Returns:
        { "PERSON": { "principal": {"min_mentions": N, "min_chapters": M}, ... }, ... }

    Percentile thresholds are relative to the book's own distribution, so tiers
    are not comparable across tomes; a series pins `strategy: absolute` to get
    thresholds that mean the same thing in every tome.
    """
    config = config or {}
    if not isinstance(config, Mapping):
        # `thresholds: auto` was the pre-STU-509 spelling; renaming the key in place
        # yields `notability: auto`, which would otherwise silently take the defaults.
        raise ValueError(f"notability must be a mapping; omit it for defaults, got {config!r}")
    percentiles = {**DEFAULT_PERCENTILES, **(config.get("percentiles") or {})}
    fallback = {**DEFAULT_FALLBACK_ABSOLUTE, **(config.get("fallback_absolute") or {})}
    per_type = config.get("per_type") or {}
    default_strategy = config.get("strategy", "percentile")
    min_entities = int(
        config.get("min_entities_for_percentile", DEFAULT_MIN_ENTITIES_FOR_PERCENTILE)
    )

    by_type: dict[str, list[int]] = defaultdict(list)
    for _, etype, count in mention_counts:
        by_type[etype].append(count)

    thresholds: dict[str, dict[str, dict[str, int]]] = {}
    for etype, counts in by_type.items():
        type_cfg = per_type.get(etype) or {}
        strategy = type_cfg.get("strategy", default_strategy)

        if strategy == "absolute":
            thresholds[etype] = {t: _tier_spec(type_cfg.get(t, fallback[t])) for t in TIERS}
            continue

        sorted_counts = sorted(counts)
        if len(sorted_counts) < min_entities:
            thresholds[etype] = {t: _tier_spec(fallback[t]) for t in TIERS}
            continue

        thresholds[etype] = {
            t: _tier_spec(_percentile(sorted_counts, percentiles[t])) for t in TIERS
        }
    return thresholds


def assign_importance(
    entity_type: str,
    total_mentions: int,
    chapters_present: int,
    thresholds: dict[str, dict[str, dict[str, int]]],
) -> str:
    """Assign importance tier based on thresholds dict.

    thresholds shape: { "PERSON": { "principal": {"min_mentions": N, "min_chapters": M} } }
    A tier is reached only when both gates pass; failing one falls through to
    the tier below.
    Falls back to "figurant" for unknown types (conservative: generate a short page).
    """
    t = thresholds.get(entity_type)
    if not t:
        return "figurant"

    for tier in TIERS:
        spec = t[tier]
        if total_mentions >= spec["min_mentions"] and chapters_present >= spec["min_chapters"]:
            return tier
    return "ignored"


def classify_entities(
    entities: list[dict],
    registries: Mapping[str, dict],
    notability: dict | None = None,
    geo_keywords=None,
    event_keywords=None,
    concept_keywords=None,
    role_words=None,
    role_patterns=None,
    geo_suffixes=None,
    chapter_texts: Mapping[str, str] | None = None,
    determiners: Iterable[str] = (),
    frontmatter_ids: Iterable[str] = (),
) -> list[dict]:
    """Enrich entities with total_mentions, chapters_present, importance, offstage.

    Args:
        entities: resolved entities from entity-resolution / relationship-extraction
        registries: {entity_type: *_full.json registry}, derived from the taxonomy
        notability: book.input.yaml `notability` block; None yields the defaults
        chapter_texts: {chapter_id: content} from chapters.json — the offstage
            signal (STU-716) and a multi-word name's count (STU-2277) read the
            book text, not the extracted mentions; without it no entity is
            offstage and the counts are the extracted ones.
        determiners: the language's articles, which do not make a name multi-word.
        frontmatter_ids: chapters extraction skips, so a name is not counted there.

    Returns:
        Same list with 4 new fields per entity.
    """
    # Step 1: compute mention counts for all entities. The surface index folds
    # in mentions from un-merged extraction clusters (STU-474) so a canonical
    # entity is counted from every surface form of its name, not just source_ids.
    surface_index = build_surface_index(*registries.values())
    chapter_texts = chapter_texts or {}
    quoted = quoted_spans_by_chapter(chapter_texts)
    skipped = set(frontmatter_ids)
    folded_texts = {
        ch: fold_typography(text) for ch, text in chapter_texts.items() if ch not in skipped
    }
    mention_data: list[tuple[str, str, int, int, bool]] = []
    for entity in entities:
        if not entity.get("relevant", True):
            mention_data.append((entity["canonical_name"], entity.get("type", "OTHER"), 0, 0, False))
            continue
        total, chapters = get_total_mentions(
            entity, registries, surface_index, folded_texts, determiners
        )
        surfaces = [entity.get("canonical_name", ""), *entity.get("aliases", [])]
        offstage = is_offstage(surfaces, chapter_texts, quoted)
        mention_data.append(
            (entity["canonical_name"], entity.get("type", "OTHER"), total, chapters, offstage)
        )

    # Step 2: compute thresholds
    threshold_input = [(name, etype, total) for name, etype, total, _, _ in mention_data]
    thresholds = compute_thresholds(threshold_input, notability)

    # Step 3: assign importance
    result = []
    for entity, (name, etype, total, chapters, offstage) in zip(entities, mention_data):
        if entity.get("relevant", True):
            importance = assign_importance(etype, total, chapters, thresholds)
        else:
            importance = "ignored"
        if offstage and importance in ("principal", "secondary"):
            importance = "figurant"
        enriched = {
            **entity,
            "total_mentions": total,
            "chapters_present": chapters,
            "importance": importance,
            "offstage": offstage,
        }
        result.append(enriched)
    return result


def _collect_context_sentences(
    entity: dict,
    registries: Mapping[str, dict],
    max_sentences: int = 20,
) -> list[str]:
    """Collect context snippets for an entity from all registries using source_ids."""
    snippets: list[str] = []
    for sid in entity.get("source_ids", []):
        for reg in registries.values():
            entry = reg.get(sid)
            if entry is None:
                continue
            for chapter_mentions in entry.mentions_by_chapter.values():
                for sentence in chapter_mentions:
                    snippets.append(sentence)
                    if len(snippets) >= max_sentences:
                        return snippets
    return snippets


def _keyword_hits(keywords, text: str) -> int:
    """Number of distinct keywords present in text as whole words."""
    return sum(1 for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", text))


def head_noun_types(lang_cfg: Mapping) -> dict[str, str]:
    """Flatten the pack's `head_noun_types` ({TYPE: [nouns]}) to {noun: TYPE}."""
    return {
        noun.lower(): entity_type
        for entity_type, nouns in (lang_cfg.get("head_noun_types") or {}).items()
        for noun in nouns
    }


def _name_head(lowered: str, connectors, determiners) -> tuple[str, int]:
    """The head noun of a name and its token count: the word before the first
    connector ("Battle of X" -> battle), else the last word ("Fae High Council")."""
    tokens = [t for t in re.split(r"[\s'’]+", lowered) if t]
    while tokens and tokens[0] in determiners:
        tokens = tokens[1:]
    if not tokens:
        return "", 0
    for i, token in enumerate(tokens[1:], start=1):
        if token in connectors:
            return tokens[i - 1], len(tokens)
    return tokens[-1], len(tokens)


def _normalize_entity_type(
    entity: dict,
    registries: Mapping[str, dict],
    geo_keywords=None,
    event_keywords=None,
    concept_keywords=None,
    geo_suffixes=None,
    person_cue_words=None,
    place_cue_words=None,
    pronouns=None,
    head_nouns: Mapping[str, str] | None = None,
    name_connectors=None,
    determiners=None,
) -> str:
    """Deterministic type normalization for common extraction confusions."""
    _geo = geo_keywords if geo_keywords is not None else frozenset()
    _evt = event_keywords if event_keywords is not None else frozenset()
    _concept = concept_keywords if concept_keywords is not None else frozenset()
    _geo_sfx = geo_suffixes if geo_suffixes is not None else frozenset()
    _person_cue = person_cue_words if person_cue_words is not None else frozenset()
    _place_cue = place_cue_words if place_cue_words is not None else frozenset()
    _pronouns = pronouns if pronouns is not None else frozenset()
    _heads = head_nouns or {}
    _determiners = frozenset(d.lower() for d in (determiners or ()))
    _connectors = frozenset(c.lower().rstrip("'’") for c in (name_connectors or ()))

    name = str(entity.get("canonical_name", "") or "").strip()
    if not name:
        return entity.get("type", "OTHER")

    lowered = name.lower()
    current_type = str(entity.get("type", "OTHER") or "OTHER").upper()

    if lowered in _concept:
        return "OTHER"

    # A named thing's head noun says what it is, whatever the extractor
    # guessed: "Battle of the Burning Plains" is an event even though "plains"
    # is a landform, a "Fae High Council" is no person. A bare head ("Battle",
    # "Crown") is a common noun, not a name, so event and object heads need a
    # qualifier; a group head stands alone ("Courts").
    head, n_tokens = _name_head(lowered, _connectors, _determiners)
    head_type = _heads.get(head)
    if head_type == "EVENT" and n_tokens >= 2:
        return "EVENT"
    if head_type in {"ORG", "FACTION"} and current_type in {"PERSON", "OTHER"}:
        return head_type
    if head_type == "OTHER" and n_tokens >= 2 and current_type == "PERSON":
        return "OTHER"
    # A landform noun in the name is a strong PLACE signal regardless of the
    # current type: "Red Desert" mis-tagged EVENT, "White Fang Mountains" a
    # bare-name PERSON — a bounded happening is never named by a geo suffix.
    name_tokens = set(re.split(r"[\s'\-]+", lowered))
    if name_tokens & _geo_sfx:
        return "PLACE"
    if lowered in {"samhuinn", "yulemas"}:
        return "EVENT"

    # The PLACE/ORG analogue of STU-541's title rule.
    if is_person_title(name, _person_cue, _pronouns):
        return "PERSON"

    context = " ".join(
        _collect_context_sentences(entity, registries)
    ).lower()
    text = f"{lowered} {context}"

    geo_hits = _keyword_hits(_geo, text)
    event_hits = _keyword_hits(_evt, text)
    concept_hits = _keyword_hits(_concept, text)

    # Conservative PERSON retag: only with explicit geopolitical evidence.
    if current_type == "PERSON":
        geo_patterns = (
            rf"\b(?:kingdom|country|continent|empire)\s+of\s+{re.escape(lowered)}\b",
            rf"\b(?:royaume|pays|continent|empire)\s+(?:d'|de )?{re.escape(lowered)}\b",
            rf"\b{re.escape(lowered)}\s+(?:kingdom|country|continent|empire)\b",
        )
        if any(re.search(pattern, text) for pattern in geo_patterns):
            return "PLACE"
        return current_type

    if concept_hits >= 2 and concept_hits >= geo_hits:
        return "OTHER"
    # A party held in a place fills its sentences with event words, so a PLACE
    # also needs one in its own name (STU-2273).
    may_be_event = current_type in {"ORG", "OTHER"} or (
        current_type == "PLACE" and _keyword_hits(_evt, lowered) > 0
    )
    if may_be_event and event_hits >= 2 and event_hits > geo_hits:
        return "EVENT"
    if current_type in {"ORG", "PLACE", "OTHER"} and geo_hits >= 2 and geo_hits >= event_hits:
        return "PLACE"

    # Cross-registry retag: PLACE entity whose source_ids include a persons_full entry
    # with ≥3 mentions was likely merged from a bare-name PLACE extraction error.
    if current_type == "PLACE":
        persons_full = registries.get("PERSON", {})
        persons_mention_count = sum(
            sum(
                len(v) if isinstance(v, list) else 1
                for v in persons_full[sid].mentions_by_chapter.values()
            )
            for sid in entity.get("source_ids", [])
            if sid in persons_full
        )
        if persons_mention_count >= 3:
            return "PERSON"

        # A name built only of place-cue vocabulary ("Palace") names a
        # category, not a referent: place_cue_words is a context signal,
        # backwards when it is all the entity's own name is made of. A real
        # place ("Emerald City", "Royal Palace of Oz") always keeps at least
        # one non-cue token, so this can never suppress it.
        if name_tokens and _place_cue and name_tokens <= _place_cue:
            return "OTHER"

    return current_type


# A role-named entity co-occurring with at least this many distinct PERSONs is treated
# as a standalone character known only by their title (e.g. "King of Adarlan") rather
# than an alias fragment to discard (STU-431).
MIN_DISTINCT_PERSONS_FOR_STANDALONE_ROLE = 3


def _is_role_entity_name(name: str, role_words=None, role_patterns=None) -> bool:
    _roles = role_words if role_words is not None else frozenset()
    _patterns = role_patterns if role_patterns is not None else ()
    lowered = (name or "").strip().lower()
    if not lowered:
        return False
    if lowered in _roles:
        return True
    if any(re.search(pattern, lowered) for pattern in _patterns):
        return True
    # Token membership: compound nouns like "Royal Guard" or "Captain Westfall"
    # qualify if at least one token is a role word.
    tokens = re.split(r"[\s'\-]+", lowered)
    if not any(token in _roles for token in tokens if token):
        return False
    # A role word inside a fully-named person is a title, not a role entity:
    # "Captain Elias Thorn" carries a two-token head noun ("Elias Thorn") that
    # is a real personal name, so merging it into a co-occurrence partner would
    # swallow the character (same head-noun rule as alias-resolution, STU-471).
    # "Captain Westfall" (one name token) still qualifies and can merge.
    name_tokens = [
        t for t in re.split(r"[\s'\-]+", (name or "").strip())
        if t and t.lower() not in _roles and t[:1].isupper()
    ]
    return len(name_tokens) < 2


def _filter_intra_entity_relationships(
    entities: list[dict],
    relationships: list[dict],
) -> list[dict]:
    """Drop relationships where both names resolve to the same canonical entity.

    After alias-resolution, two names that were separate pre-merge entities may
    now be the canonical_name and an alias of the same entity.  Keeping such
    pairs would produce absurd self-relations in the wiki output (STU-282).
    """
    name_to_canonical: dict[str, str] = {}
    for entity in entities:
        canonical = entity.get("canonical_name", "")
        if not canonical:
            continue
        name_to_canonical[canonical.lower()] = canonical
        for alias in entity.get("aliases", []):
            if alias:
                name_to_canonical[alias.lower()] = canonical

    result = []
    for rel in relationships:
        a = name_to_canonical.get((rel.get("entity_a") or "").lower())
        b = name_to_canonical.get((rel.get("entity_b") or "").lower())
        if a and b and a == b:
            continue
        result.append(rel)
    return result


def _build_alias_merge_map(entities: list[dict]) -> dict[str, str]:
    """Map every alias (and canonical_name) to its canonical_name.

    Used to canonicalize relationship names after alias-resolution so that
    'Chaol', 'Captain Westfall', and 'Chaol Westfall' all rewrite to the
    canonical, and duplicate pairs are aggregated by _rewrite_relationships.
    """
    m: dict[str, str] = {}
    for e in entities:
        canonical = e.get("canonical_name", "")
        if not canonical:
            continue
        for name in [canonical] + list(e.get("aliases", [])):
            if name:
                m[name] = canonical
    return m


def _rewrite_relationships(relationships: list[dict], merge_map: dict[str, str]) -> list[dict]:
    """Rewrite relationships after merges and aggregate duplicate pairs."""
    aggregated: dict[tuple[str, str], dict] = {}
    for rel in relationships:
        a = merge_map.get(rel.get("entity_a", ""), rel.get("entity_a", ""))
        b = merge_map.get(rel.get("entity_b", ""), rel.get("entity_b", ""))
        if not a or not b or a == b:
            continue
        key = tuple(sorted((a, b)))
        base = aggregated.get(key)
        if base is None:
            base = {k: v for k, v in rel.items()}
            base["entity_a"], base["entity_b"] = key
            base["cooccurrence_count"] = int(rel.get("cooccurrence_count", 0) or 0)
            aggregated[key] = base
        else:
            base["cooccurrence_count"] = int(base.get("cooccurrence_count", 0) or 0) + int(
                rel.get("cooccurrence_count", 0) or 0
            )
    return list(aggregated.values())


def _merge_entity_fields(target: dict, source: dict) -> None:
    target_aliases = list(target.get("aliases", []))
    source_aliases = list(source.get("aliases", []))
    if source.get("canonical_name"):
        source_aliases.append(source["canonical_name"])
    merged_aliases = []
    seen = set()
    for alias in target_aliases + source_aliases:
        if not alias or alias == target.get("canonical_name") or alias in seen:
            continue
        seen.add(alias)
        merged_aliases.append(alias)
    target["aliases"] = merged_aliases
    target["source_ids"] = sorted(set(target.get("source_ids", [])) | set(source.get("source_ids", [])))
    target["relevant"] = bool(target.get("relevant", True) or source.get("relevant", True))


def _canonicalize_role_entities(
    entities: list[dict],
    relationships: list[dict],
    role_words=None,
    role_patterns=None,
) -> list[dict]:
    """Mark as ignored the role entities that name nobody; keep the ones that name a character.

    A role entity is never merged into another entity here (STU-549). Merging it into
    its dominant co-occurrence partner deleted the antagonist: 'King Galbatorix' shares
    scenes with Eragon above all, because that is what a protagonist is, so the rule
    named the protagonist every time. Measured over the cached books it fired 3 times
    with 0 true positives — 'King Galbatorix' and 'The Shade' into Eragon, 'Mr Tumnus'
    into Lucy — and it read no sentence saying the two names are one person. The paths
    that do read one run earlier, in alias-resolution: _detect_title_alias matches the
    remainder lexically ('Captain Westfall' / 'Chaol Westfall'), _detect_pure_title_in_context
    requires apposition.

    A role entity co-occurring with fewer than MIN_DISTINCT_PERSONS_FOR_STANDALONE_ROLE
    distinct PERSONs is a noise fragment; above that it is a character known only by
    their title (e.g. "King of Adarlan") and stays (STU-431).
    """
    person_names = {e.get("canonical_name", "") for e in entities if e.get("type") == "PERSON"}

    for entity in entities:
        name = entity.get("canonical_name", "")
        if not name or not _is_role_entity_name(name, role_words=role_words, role_patterns=role_patterns):
            continue

        partners = {
            other
            for rel in relationships
            for this, other in ((rel.get("entity_a"), rel.get("entity_b")), (rel.get("entity_b"), rel.get("entity_a")))
            if this == name and other in person_names
        }
        if len(partners) < MIN_DISTINCT_PERSONS_FOR_STANDALONE_ROLE:
            entity["type"] = "OTHER"
            entity["relevant"] = False

    return entities


def _apply_entity_overrides(
    entities: list[dict],
    relationships: list[dict],
    overrides: dict | None,
) -> tuple[list[dict], list[dict], dict[str, str]]:
    """Apply per-book entity overrides: force_type, exclude, merge_into."""
    if not isinstance(overrides, dict) or not overrides:
        return entities, relationships, {}

    by_name = {e.get("canonical_name", ""): e for e in entities if e.get("canonical_name")}
    merge_map: dict[str, str] = {}

    for name, rule in overrides.items():
        if not isinstance(rule, dict):
            continue
        source = by_name.get(name)
        if not source:
            continue

        force_type = rule.get("force_type")
        if isinstance(force_type, str):
            ft = force_type.strip().upper()
            if ft in _VALID_TYPES:
                source["type"] = ft
        if bool(rule.get("exclude")):
            source["relevant"] = False
            if source.get("type") not in {"EVENT", "OTHER"}:
                source["type"] = "OTHER"

        merge_into = rule.get("merge_into")
        if isinstance(merge_into, str) and merge_into in by_name and merge_into != name:
            target = by_name[merge_into]
            _merge_entity_fields(target, source)
            source["relevant"] = False
            merge_map[name] = merge_into

    filtered = [e for e in entities if e.get("canonical_name") not in merge_map]
    rewritten = _rewrite_relationships(relationships, merge_map)
    return filtered, rewritten, merge_map


def _load_type_corrections(processing_dir: Path) -> dict[str, str]:
    """Load persisted LLM type corrections from entity_type_corrections.json.

    Returns a dict of { lowercase_name: target_type } for matching against
    entity canonical_name and aliases. Returns {} if file is absent.
    """
    p = processing_dir / "entity_type_corrections.json"
    if not p.exists():
        return {}
    with open(p, encoding="utf-8") as f:
        corrections = json.load(f)
    return {c["name"].lower(): c["to"] for c in corrections if "name" in c and "to" in c}


def _apply_llm_type_corrections(
    entities: list[dict],
    corrections_map: dict[str, str],
) -> None:
    """Apply persisted LLM type corrections to entities (in-place).

    Matches by canonical_name first, then aliases (all lowercase).
    Corrections have lower priority than _apply_entity_overrides —
    call this BEFORE entity_overrides in run_studio_mode().
    """
    for entity in entities:
        name = (entity.get("canonical_name") or "").lower()
        match = corrections_map.get(name)
        if match is None:
            for alias in entity.get("aliases", []):
                match = corrections_map.get((alias or "").lower())
                if match is not None:
                    break
        if match is not None and entity.get("type") != match:
            print(
                f"[CORRECTIONS] {entity['canonical_name']}: {entity['type']} → {match} (from entity_type_corrections.json)",
                file=sys.stderr,
            )
            entity["type"] = match


# --- Studio entrypoint ---

def _load_entity_files(processing_dir: Path) -> dict[str, dict]:
    """Read every NER type's *_full.json into {entity_type: registry}.

    The type→file map is derived from the taxonomy (STU-586): a new NER type
    declared in base.yaml (e.g. FACTION) is loaded and counted by construction,
    instead of being dropped by a hardcoded four-type table. Missing files yield
    an empty registry.
    """
    registries: dict[str, dict] = {}
    for etype, filename, json_key in full_registry_files():
        p = processing_dir / filename
        registries[etype] = studio_io.load_full_file(p, json_key) if p.exists() else {}
    return registries


def _load_frontmatter_ids(processing_dir: Path) -> set[str]:
    """Ids section-filter tagged in epub_data.json; chapters.json drops the flag."""
    path = processing_dir / "epub_data.json"
    if not path.exists():
        return set()
    chapters = json.loads(path.read_text(encoding="utf-8")).get("chapters", [])
    return {ch["id"] for ch in chapters if is_frontmatter_chapter(ch)}


def _load_chapter_texts(processing_dir: Path) -> dict[str, str]:
    """{chapter_id: content} from chapters.json, empty when it is missing.

    Absent chapter text means no offstage signal (STU-716) and extracted counts
    only (STU-2277), never a failure — a stale artifact set must still classify.
    """
    path = processing_dir / "chapters.json"
    if not path.exists():
        print(f"[WARN] {path.name} not found — no offstage signal, extracted counts only", file=sys.stderr)
        return {}
    chapters = json.loads(path.read_text(encoding="utf-8")).get("chapters", {})
    if isinstance(chapters, list):
        return {c["id"]: c["content"] for c in chapters}
    return chapters


def run_studio_mode() -> None:
    payload = studio_io.read_payload()
    prev_outputs = payload.get("previous_outputs", {})
    all_stage_outputs = payload.get("all_stage_outputs", {})
    rel_output = (
        prev_outputs.get("relationship-extraction")
        or all_stage_outputs.get("relationship-extraction")
        or {}
    )
    # Entities: prefer the last stage that merged them — alias-adjudication (STU-539)
    # runs after alias-resolution and re-emits its payload, so its output supersedes.
    # Fall back to relationship-extraction (original pipeline order) for compatibility.
    alias_output = (
        prev_outputs.get("alias-adjudication")
        or all_stage_outputs.get("alias-adjudication")
        or prev_outputs.get("alias-resolution")
        or all_stage_outputs.get("alias-resolution")
        or {}
    )
    entities = alias_output.get("entities") or rel_output.get("entities", [])
    narrator = alias_output.get("narrator") or rel_output.get("narrator", None)
    # Strip sample_contexts and chapters from relationships — not needed by wiki-generation
    # (reduces context size from ~800k to manageable for the writer LLM)
    relationships = [
        {k: v for k, v in r.items() if k not in ("sample_contexts", "chapters")}
        for r in rel_output.get("relationships", [])
    ]
    # STU-285: canonicalize alias names → canonical_name, then deduplicate and aggregate
    alias_map = _build_alias_merge_map(entities)
    relationships = _rewrite_relationships(relationships, alias_map)
    relationships = _filter_intra_entity_relationships(entities, relationships)

    if not entities:
        json.dump({"error": "missing relationship-extraction output"}, sys.stdout, ensure_ascii=False)
        sys.exit(1)

    additional_ctx = payload.get("additional_context", "")
    book_input = yaml.safe_load(additional_ctx) if additional_ctx else {}
    notability = book_input.get("notability") or {}
    entity_overrides = book_input.get("entity_overrides", {})

    # Language-specific keyword sets from cue_words JSON
    spacy_model = book_input.get("spacy_model", "en_core_web_lg")
    language = (
        book_input.get("export", {}).get("categories", {}).get("language")
        or infer_language(spacy_model)
    )
    lang_cfg = load_lang_config(language)
    geo_keywords = frozenset(lang_cfg.get("geo_keywords", []))
    event_keywords = frozenset(lang_cfg.get("event_keywords", []))
    geo_suffixes = frozenset(lang_cfg.get("geo_suffixes", []))
    person_cue_words = frozenset(lang_cfg.get("person_cue_words", []))
    place_cue_words = frozenset(lang_cfg.get("place_cue_words", []))
    pronouns = frozenset(lang_cfg.get("pronouns", []))
    determiners = tuple(lang_cfg.get("determiners", []))
    head_nouns = head_noun_types(lang_cfg)

    # Book-specific classification hints from book YAML
    classification = book_input.get("classification", {})
    concept_keywords = frozenset(classification.get("concept_keywords", []))
    role_words = frozenset(classification.get("role_words", [])) or frozenset(lang_cfg.get("role_words", []))
    role_patterns = tuple(classification.get("role_patterns", [])) or tuple(lang_cfg.get("role_patterns", []))

    paths = studio_io.paths_from_payload(payload)
    registries = _load_entity_files(paths.processing)
    chapter_texts = _load_chapter_texts(paths.processing)

    # Deterministic type normalization before scoring.
    for entity in entities:
        entity["type"] = _normalize_entity_type(
            entity, registries,
            geo_keywords=geo_keywords,
            event_keywords=event_keywords,
            concept_keywords=concept_keywords,
            geo_suffixes=geo_suffixes,
            person_cue_words=person_cue_words,
            place_cue_words=place_cue_words,
            pronouns=pronouns,
            head_nouns=head_nouns,
            name_connectors=lang_cfg.get("name_connectors", []),
            determiners=determiners,
        )

    # Apply persisted LLM type corrections (STU-302).
    # Priority: after heuristic normalization, before role canonicalization and manual overrides.
    llm_corrections = _load_type_corrections(paths.processing)
    _apply_llm_type_corrections(entities, llm_corrections)

    # A role entity naming too few people to be a character should not become a page.
    entities = _canonicalize_role_entities(
        entities,
        relationships,
        role_words=role_words,
        role_patterns=role_patterns,
    )

    # Optional per-book explicit overrides (highest priority).
    entities, relationships, _ = _apply_entity_overrides(
        entities,
        relationships,
        entity_overrides,
    )

    enriched = classify_entities(
        entities,
        registries,
        notability,
        geo_keywords=geo_keywords,
        event_keywords=event_keywords,
        concept_keywords=concept_keywords,
        role_words=role_words,
        role_patterns=role_patterns,
        geo_suffixes=geo_suffixes,
        chapter_texts=chapter_texts,
        determiners=determiners,
        frontmatter_ids=_load_frontmatter_ids(paths.processing),
    )

    from collections import Counter
    importance_counts = Counter(e["importance"] for e in enriched)

    stats = {
        "principal": importance_counts.get("principal", 0),
        "secondary": importance_counts.get("secondary", 0),
        "figurant": importance_counts.get("figurant", 0),
        "ignored": importance_counts.get("ignored", 0),
        "strategy_used": notability.get("strategy", "percentile"),
    }

    output = {
        "entities": enriched,
        "relationships": relationships,
        "stats": stats,
        "narrator": narrator,
    }

    # save_artifact's field order (canonical_name, type, total_mentions, ...)
    # differs from `enriched`'s insertion order (source fields first, tiering
    # fields appended), so stdout keeps the raw `output` dict — the validated
    # bundle only governs the on-disk artifact.
    bundle = ClassifiedBundle(
        entities=[ClassifiedEntity(**e) for e in enriched],
        relationships=[Relationship(**r) for r in relationships],
        stats=stats,
        narrator=narrator,
    )
    paths.processing.mkdir(parents=True, exist_ok=True)
    studio_io.save_artifact(paths.processing / "entities_classified.json", bundle, ClassifiedBundle)

    json.dump(output, sys.stdout, ensure_ascii=False)


def run_test_mode() -> None:
    """Hardcoded Le Jeu de l'Ange data for local testing."""
    entities = [
        {"canonical_name": "David Martín", "type": "PERSON", "source_ids": ["entity_001"],
         "aliases": ["Martín", "David"], "relevant": True},
        {"canonical_name": "Pedro Vidal", "type": "PERSON", "source_ids": ["entity_002"],
         "aliases": ["Vidal"], "relevant": True},
        {"canonical_name": "le libraire", "type": "PERSON", "source_ids": ["entity_003"],
         "aliases": [], "relevant": True},
    ]
    persons_full = {
        "entity_001": {"type": "PERSON", "raw_mentions": ["David Martín"],
                       "first_seen": "ch01",
                       "mentions_by_chapter": {"ch01": ["m1", "m2", "m3"], "ch02": ["m4", "m5"],
                                               "ch03": ["m6", "m7"], "ch04": ["m8"]}},
        "entity_002": {"type": "PERSON", "raw_mentions": ["Pedro Vidal"],
                       "first_seen": "ch02",
                       "mentions_by_chapter": {"ch02": ["v1", "v2"], "ch03": ["v3"]}},
        "entity_003": {"type": "PERSON", "raw_mentions": ["le libraire"],
                       "first_seen": "ch05",
                       "mentions_by_chapter": {"ch05": ["l1"]}},
    }
    enriched = classify_entities(entities, {"PERSON": persons_full})
    for e in enriched:
        print(f"{e['canonical_name']:30s}  mentions={e['total_mentions']:3d}  chapters={e['chapters_present']}  importance={e['importance']}")


if __name__ == "__main__":
    if "--test" in sys.argv:
        run_test_mode()
    else:
        run_studio_mode()
