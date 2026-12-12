"""Tests for scripts/entity_classification.py — importance classification."""
import json
import sys
import os

import pytest
import yaml
from scripts.entity_classification import (
    _apply_entity_overrides,
    _apply_llm_type_corrections,
    _build_alias_merge_map,
    _canonicalize_role_entities,
    _filter_intra_entity_relationships,
    _is_role_entity_name,
    _load_type_corrections,
    _normalize_entity_type,
    get_total_mentions,
    build_surface_index,
    compute_thresholds,
    assign_importance,
    classify_entities,
)
from wiki_creator.lang import load_lang_config
from wiki_creator.types import EntityFull


def _pf(records: dict) -> dict:
    """Wrap plain *_full-shaped record dicts as EntityFull, as load_full_file yields."""
    return {
        eid: EntityFull(
            type=v.get("type", "PERSON"),
            raw_mentions=v.get("raw_mentions", []),
            first_seen=v.get("first_seen", ""),
            mention_count=v.get("mention_count", 0),
            mentions_by_chapter=v.get("mentions_by_chapter", {}),
            mention_spans_by_chapter=v.get("mention_spans_by_chapter", {}),
        )
        for eid, v in records.items()
    }

_EN = load_lang_config("en")
_GEO_SUFFIXES = frozenset(_EN.get("geo_suffixes", []))
_ROLE_WORDS = frozenset(_EN.get("role_words", []))
_ROLE_PATTERNS = tuple(_EN.get("role_patterns", []))


# --- Fixtures ---

PERSONS_FULL = {
    "persons_full": _pf({
        "entity_001": {
            "type": "PERSON",
            "raw_mentions": ["David Martín", "Martín"],
            "first_seen": "ch01",
            "mentions_by_chapter": {
                "ch01": ["David Martín entra.", "Martín sourit."],
                "ch02": ["Martín écrivait."],
                "ch03": ["David Martín sortit.", "Il rêvait."],
            },
        },
        "entity_002": {
            "type": "PERSON",
            "raw_mentions": ["Pedro Vidal"],
            "first_seen": "ch02",
            "mentions_by_chapter": {
                "ch02": ["Pedro Vidal arriva."],
            },
        },
        "entity_003": {
            "type": "PERSON",
            "raw_mentions": ["le libraire"],
            "first_seen": "ch05",
            "mentions_by_chapter": {
                "ch05": ["le libraire ferma."],
            },
        },
    })
}

PLACES_FULL = {
    "places_full": _pf({
        "place_001": {
            "type": "PLACE",
            "raw_mentions": ["Barcelone"],
            "first_seen": "ch01",
            "mentions_by_chapter": {
                "ch01": ["à Barcelone", "dans Barcelone"],
                "ch02": ["Barcelone s'endormait."],
            },
        }
    })
}

ORGS_FULL = {"orgs_full": _pf({})}


# --- get_total_mentions ---

def test_get_total_mentions_sums_across_chapters():
    entity = {"type": "PERSON", "source_ids": ["entity_001"]}
    persons = PERSONS_FULL["persons_full"]
    total, chapters = get_total_mentions(entity, {"PERSON": persons})
    assert total == 5  # ch01: 2, ch02: 1, ch03: 2
    assert chapters == 3


def test_get_total_mentions_counts_every_span_not_the_stored_passages():
    persons = _pf({"e1": {
        "raw_mentions": ["Toto"],
        "mentions_by_chapter": {"ch01": ["a", "b", "c"]},
        "mention_spans_by_chapter": {"ch01": [{"surface": "Toto", "start": i, "end": i + 4} for i in range(10)]},
    }})
    total, chapters = get_total_mentions({"type": "PERSON", "source_ids": ["e1"]}, {"PERSON": persons})
    assert (total, chapters) == (10, 1)


def test_get_total_mentions_without_spans_counts_passages():
    persons = _pf({"e1": {"raw_mentions": ["Toto"], "mentions_by_chapter": {"ch01": ["a", "b", "c"]}}})
    total, chapters = get_total_mentions({"type": "PERSON", "source_ids": ["e1"]}, {"PERSON": persons})
    assert (total, chapters) == (3, 1)


def test_get_total_mentions_multiple_source_ids():
    # entity_001 has 5 mentions, entity_002 has 1 — combined entity has 6
    entity = {"type": "PERSON", "source_ids": ["entity_001", "entity_002"]}
    persons = PERSONS_FULL["persons_full"]
    total, chapters = get_total_mentions(entity, {"PERSON": persons})
    assert total == 6
    assert chapters == 3  # ch01, ch02, ch03 (entity_002's ch02 already counted)


def test_get_total_mentions_place():
    entity = {"type": "PLACE", "source_ids": ["place_001"]}
    places = PLACES_FULL["places_full"]
    total, chapters = get_total_mentions(entity, {"PLACE": places})
    assert total == 3
    assert chapters == 2


def test_get_total_mentions_unknown_source_id():
    entity = {"type": "PERSON", "source_ids": ["nonexistent"]}
    total, chapters = get_total_mentions(entity, {})
    assert total == 0
    assert chapters == 0


def test_get_total_mentions_unknown_type():
    entity = {"type": "EVENT", "source_ids": ["entity_001"]}
    total, chapters = get_total_mentions(entity, {})
    assert total == 0
    assert chapters == 0


def test_get_total_mentions_counts_faction(tmp_path):
    """STU-586: FACTION is a first-order NER type (STU-505) but its registry was
    never threaded, so every FACTION entity read total_mentions=0 and got promoted
    to principal. Its *_full.json mentions must now be counted like any other type."""
    factions = _pf({
        "faction_001": {
            "type": "FACTION",
            "raw_mentions": ["Humans"],
            "mentions_by_chapter": {"C01": ["The Humans came.", "Humans fled."], "C02": ["Humans."]},
        }
    })
    entity = {"type": "FACTION", "canonical_name": "Humans", "source_ids": ["faction_001"]}
    total, chapters = get_total_mentions(entity, {"FACTION": factions})
    assert total == 3
    assert chapters == 2


def test_load_entity_files_covers_every_ner_type(tmp_path):
    """STU-586 acceptance: the registry map is derived from the taxonomy, so a new
    NER type declared in base.yaml is loaded (not silently absent). FACTION, added
    in STU-505, must be a key even when its file is missing."""
    from scripts.entity_classification import _load_entity_files
    from wiki_creator.entity_taxonomy import ner_types

    registries = _load_entity_files(tmp_path)
    assert set(registries) == set(ner_types())
    assert "FACTION" in registries


# --- STU-474: surface-form aggregation across un-merged clusters ---

# A central character whose surfaces landed in three separate extraction
# clusters; only the junk 1-mention cluster made it into source_ids.
NEHEMIA_PERSONS = _pf({
    "entity_048": {  # junk cluster that source_ids points at
        "type": "PERSON",
        "raw_mentions": ["Ianticipate"],
        "mentions_by_chapter": {"C10": ["Ianticipate nothing."]},
    },
    "entity_216": {  # real Nehemia surface, never merged in
        "type": "PERSON",
        "raw_mentions": ["Nehemia"],
        "mentions_by_chapter": {
            "C05": ["Nehemia laughed.", "Nehemia crossed the hall."],
            "C06": ["Nehemia read the scroll."],
        },
    },
    "entity_219": {  # possessive surface of the same person
        "type": "PERSON",
        "raw_mentions": ["Nehemia'"],
        "mentions_by_chapter": {"C07": ["Nehemia's guards waited."]},
    },
})


def test_get_total_mentions_source_ids_only_undercounts():
    """Baseline: without the surface index a mis-clustered entity reads ~1."""
    entity = {"type": "PERSON", "canonical_name": "Nehemia", "source_ids": ["entity_048"]}
    total, chapters = get_total_mentions(entity, {"PERSON": NEHEMIA_PERSONS})
    assert total == 1
    assert chapters == 1


def test_get_total_mentions_surface_index_recovers_unmerged_mentions():
    """STU-474: surface aggregation folds every surface form of the canonical
    name (incl. possessive) plus the source_id cluster, without double-counting."""
    entity = {"type": "PERSON", "canonical_name": "Nehemia", "source_ids": ["entity_048"]}
    index = build_surface_index(NEHEMIA_PERSONS)
    total, chapters = get_total_mentions(
        entity, {"PERSON": NEHEMIA_PERSONS}, surface_index=index
    )
    assert total == 5  # entity_048: 1, entity_216: 3, entity_219: 1
    assert chapters == 4  # C10, C05, C06, C07


def test_get_total_mentions_surface_index_matches_aliases():
    entity = {"type": "PERSON", "canonical_name": "Celaena", "aliases": ["Nehemia"]}
    index = build_surface_index(NEHEMIA_PERSONS)
    total, _ = get_total_mentions(entity, {"PERSON": NEHEMIA_PERSONS}, surface_index=index)
    assert total == 4  # entity_216 (3) + entity_219 (1) via the alias surface


def test_get_total_mentions_surface_index_no_double_count():
    """A cluster reachable via both source_ids and surface is counted once."""
    entity = {"type": "PERSON", "canonical_name": "Nehemia", "source_ids": ["entity_216"]}
    index = build_surface_index(NEHEMIA_PERSONS)
    total, _ = get_total_mentions(entity, {"PERSON": NEHEMIA_PERSONS}, surface_index=index)
    assert total == 4  # entity_216 counted once, + entity_219


def test_classify_entities_promotes_undercounted_central_character():
    """STU-474 non-regression: Nehemia must not rank figurant when her surfaces
    are spread across un-merged clusters."""
    entities = [
        {"canonical_name": "Nehemia", "type": "PERSON", "source_ids": ["entity_048"],
         "aliases": [], "relevant": True},
        # Filler so percentile thresholds have >= min_entities_for_percentile entities.
        {"canonical_name": "Extra1", "type": "PERSON", "source_ids": ["e1"], "relevant": True},
        {"canonical_name": "Extra2", "type": "PERSON", "source_ids": ["e2"], "relevant": True},
        {"canonical_name": "Extra3", "type": "PERSON", "source_ids": ["e3"], "relevant": True},
    ]
    persons = dict(NEHEMIA_PERSONS)
    persons.update(_pf({
        "e1": {"type": "PERSON", "raw_mentions": ["Extra1"], "mentions_by_chapter": {"C01": ["a"]}},
        "e2": {"type": "PERSON", "raw_mentions": ["Extra2"], "mentions_by_chapter": {"C01": ["b"]}},
        "e3": {"type": "PERSON", "raw_mentions": ["Extra3"], "mentions_by_chapter": {"C01": ["c"]}},
    }))
    result = classify_entities(entities, {"PERSON": persons})
    nehemia = next(e for e in result if e["canonical_name"] == "Nehemia")
    assert nehemia["total_mentions"] == 5
    assert nehemia["importance"] != "figurant"


# --- compute_thresholds ---

def test_compute_thresholds_returns_thresholds_per_type():
    mention_counts = [
        ("A", "PERSON", 100),
        ("B", "PERSON", 50),
        ("C", "PERSON", 20),
        ("D", "PERSON", 10),
        ("E", "PERSON", 5),
        ("F", "PERSON", 2),
        ("G", "PERSON", 1),
        ("H", "PERSON", 1),
        ("I", "PERSON", 0),
        ("J", "PERSON", 0),
    ]
    thresholds = compute_thresholds(mention_counts)
    assert "PERSON" in thresholds
    t = thresholds["PERSON"]
    assert t["principal"]["min_mentions"] > t["secondary"]["min_mentions"] > t["figurant"]["min_mentions"] >= 0


def test_compute_thresholds_single_entity():
    mention_counts = [("A", "PERSON", 10)]
    thresholds = compute_thresholds(mention_counts)
    # Should not crash with a single entity
    assert "PERSON" in thresholds


def test_compute_thresholds_few_entities_uses_absolute_floor():
    # n=2 PLACEs: percentiles collapse → Calaculla (3 mentions) must NOT be "principal"
    mention_counts = [
        ("White Fang Mountains", "PLACE", 4),
        ("Calaculla", "PLACE", 3),
    ]
    thresholds = compute_thresholds(mention_counts)
    t = thresholds["PLACE"]
    # With only 2 entities, principal threshold must require substantially more than 3 mentions
    assert t["principal"]["min_mentions"] > 3, (
        f"principal threshold {t['principal']['min_mentions']} too low: Calaculla (3 mentions) "
        "would be assigned 'principal'"
    )


def test_compute_thresholds_single_entity_not_principal_with_few_mentions():
    # A single entity with few mentions should not become "principal"
    mention_counts = [("Calaculla", "PLACE", 3)]
    thresholds = compute_thresholds(mention_counts)
    importance = assign_importance("PLACE", 3, 1, thresholds)
    assert importance != "principal", (
        f"3-mention entity should not be 'principal', got {importance!r}"
    )


def test_compute_thresholds_three_entities_conservative():
    # n=3: still below min_entities_for_percentile — principal must not be trivially reachable
    mention_counts = [
        ("A", "PLACE", 5),
        ("B", "PLACE", 4),
        ("C", "PLACE", 3),
    ]
    thresholds = compute_thresholds(mention_counts)
    t = thresholds["PLACE"]
    assert t["principal"]["min_mentions"] > 5, (
        f"principal threshold {t['principal']['min_mentions']} is ≤ 5: an entity with only 5 mentions "
        "should not reach 'principal' when n < min_entities_for_percentile"
    )


def test_compute_thresholds_separate_types():
    mention_counts = [
        ("Paris", "PLACE", 30),
        ("Lyon", "PLACE", 5),
        ("Acme", "ORG", 15),
    ]
    thresholds = compute_thresholds(mention_counts)
    assert "PLACE" in thresholds
    assert "ORG" in thresholds
    assert "PERSON" not in thresholds


# --- assign_importance (auto thresholds) ---

def test_assign_importance_principal():
    thresholds = {"PERSON": {
        "principal": {"min_mentions": 90, "min_chapters": 0},
        "secondary": {"min_mentions": 40, "min_chapters": 0},
        "figurant": {"min_mentions": 10, "min_chapters": 0},
    }}
    importance = assign_importance("PERSON", 100, 15, thresholds)
    assert importance == "principal"


def test_assign_importance_secondary():
    thresholds = {"PERSON": {
        "principal": {"min_mentions": 90, "min_chapters": 0},
        "secondary": {"min_mentions": 40, "min_chapters": 0},
        "figurant": {"min_mentions": 10, "min_chapters": 0},
    }}
    importance = assign_importance("PERSON", 50, 5, thresholds)
    assert importance == "secondary"


def test_assign_importance_figurant():
    thresholds = {"PERSON": {
        "principal": {"min_mentions": 90, "min_chapters": 0},
        "secondary": {"min_mentions": 40, "min_chapters": 0},
        "figurant": {"min_mentions": 10, "min_chapters": 0},
    }}
    importance = assign_importance("PERSON", 15, 2, thresholds)
    assert importance == "figurant"


def test_assign_importance_ignored():
    thresholds = {"PERSON": {
        "principal": {"min_mentions": 90, "min_chapters": 0},
        "secondary": {"min_mentions": 40, "min_chapters": 0},
        "figurant": {"min_mentions": 10, "min_chapters": 0},
    }}
    importance = assign_importance("PERSON", 3, 1, thresholds)
    assert importance == "ignored"


def test_assign_importance_unknown_type_defaults_figurant():
    # EVENT type: no threshold defined → conservative default
    importance = assign_importance("EVENT", 5, 1, {})
    assert importance == "figurant"


# --- classify_entities (integration) ---

def test_classify_entities_enriches_with_importance():
    entities = [
        {"canonical_name": "David Martín", "type": "PERSON", "source_ids": ["entity_001"], "relevant": True},
        {"canonical_name": "le libraire", "type": "PERSON", "source_ids": ["entity_003"], "relevant": True},
    ]
    enriched = classify_entities(
        entities,
        {
            "PERSON": PERSONS_FULL["persons_full"],
            "PLACE": PLACES_FULL["places_full"],
            "ORG": ORGS_FULL["orgs_full"],
        },
    )
    assert len(enriched) == 2
    martín = next(e for e in enriched if e["canonical_name"] == "David Martín")
    libraire = next(e for e in enriched if e["canonical_name"] == "le libraire")
    assert "total_mentions" in martín
    assert "chapters_present" in martín
    assert "importance" in martín
    assert martín["total_mentions"] == 5
    # David Martín has more mentions → higher importance than le libraire
    importance_order = ["principal", "secondary", "figurant", "ignored"]
    assert importance_order.index(martín["importance"]) <= importance_order.index(libraire["importance"])


def test_classify_entities_skips_irrelevant():
    entities = [
        {"canonical_name": "Artefact", "type": "PERSON", "source_ids": [], "relevant": False},
    ]
    enriched = classify_entities(entities, {})
    # Irrelevant entities are still in output but with importance = "ignored"
    assert enriched[0]["importance"] == "ignored"


def test_classify_entities_passthrough_extra_fields():
    entities = [
        {"canonical_name": "David Martín", "type": "PERSON", "source_ids": ["entity_001"],
         "relevant": True, "aliases": ["Martín"]},
    ]
    enriched = classify_entities(
        entities, {"PERSON": PERSONS_FULL["persons_full"]}
    )
    assert enriched[0]["aliases"] == ["Martín"]


def test_normalize_entity_type_retags_geopolitical_name_to_place():
    entities = _pf({
        "entity_x": {
            "mentions_by_chapter": {
                "ch01": ["She left the kingdom of Adarlan."],
                "ch02": ["Across the country, Adarlan prepared for war."],
            }
        }
    })
    entity = {"canonical_name": "Adarlan", "type": "PERSON", "source_ids": ["entity_x"], "aliases": []}
    new_type = _normalize_entity_type(entity, {"PERSON": entities})
    assert new_type == "PLACE"


def test_normalize_entity_type_keeps_person_when_context_has_generic_geo_words():
    entities = _pf({
        "entity_n": {
            "mentions_by_chapter": {
                "ch01": ["Nehemia spoke about the kingdom and the war."],
                "ch02": ["In the country, Nehemia sought allies."],
            }
        }
    })
    entity = {"canonical_name": "Nehemia", "type": "PERSON", "source_ids": ["entity_n"], "aliases": []}
    new_type = _normalize_entity_type(entity, {"PERSON": entities})
    assert new_type == "PERSON"


_EVENT_KEYWORDS = frozenset({"festival", "feast", "ceremony", "celebration", "eve"})
_GEO_KEYWORDS = frozenset({"kingdom", "country", "land", "sea"})


def _retype(name, entity_type, sentences, **kwargs):
    registry = _pf({"entity_x": {"mentions_by_chapter": {"ch01": sentences}}})
    entity = {"canonical_name": name, "type": entity_type, "source_ids": ["entity_x"], "aliases": []}
    return _normalize_entity_type(entity, {entity_type: registry}, **kwargs)


@pytest.mark.parametrize("sentence", [
    "Every evening there was a celebration in Foxville.",
    "The feast in Foxville followed the ceremony and the celebration.",
])
def test_normalize_place_is_not_retyped_event_from_its_context(sentence):
    """STU-2273: a place where a party happens is still a place."""
    assert _retype("Foxville", "PLACE", [sentence], event_keywords=_EVENT_KEYWORDS) == "PLACE"


def test_normalize_place_named_after_an_event_word_becomes_event():
    new_type = _retype(
        "Lantern Festival", "PLACE",
        ["The Lantern Festival ended with a feast."],
        event_keywords=_EVENT_KEYWORDS,
    )
    assert new_type == "EVENT"


def test_normalize_org_is_retyped_event_from_whole_words_in_its_context():
    new_type = _retype(
        "Lanternmas", "ORG",
        ["The feast of Lanternmas followed the ceremony."],
        event_keywords=_EVENT_KEYWORDS,
    )
    assert new_type == "EVENT"


@pytest.mark.parametrize("sentence", [
    "Several came to the celebration of Quox every evening.",
    "Quox was seated on an island.",
])
def test_normalize_keywords_do_not_match_inside_other_words(sentence):
    """STU-2273: `eve` is not in "every", `sea` is not in "seated"."""
    new_type = _retype(
        "Quox", "OTHER", [sentence],
        geo_keywords=_GEO_KEYWORDS, event_keywords=_EVENT_KEYWORDS,
    )
    assert new_type == "OTHER"


def test_normalize_concept_keywords_do_not_match_inside_other_words():
    """STU-2273: one "wyrdmarks" is one concept hit, not one per keyword it contains."""
    new_type = _retype(
        "Quox", "PLACE", ["The wyrdmarks at Quox glowed."],
        concept_keywords=frozenset({"wyrd", "wyrdmark", "wyrdmarks"}),
    )
    assert new_type == "PLACE"


def test_canonicalize_role_entities_never_merges_a_role_into_its_co_occurrence_partner():
    """Co-occurrence is not identity (STU-549).

    'King Galbatorix' is the antagonist; he shares scenes with the protagonist more
    than with anyone else, which is exactly what a protagonist means. Merging on that
    signal made him an alias of Eragon and deleted the character.
    """
    entities = [
        {"canonical_name": "Eragon", "type": "PERSON", "aliases": [], "source_ids": ["e1"], "relevant": True},
        {"canonical_name": "Brom", "type": "PERSON", "aliases": [], "source_ids": ["e2"], "relevant": True},
        {"canonical_name": "Murtagh", "type": "PERSON", "aliases": [], "source_ids": ["e3"], "relevant": True},
        {"canonical_name": "King Galbatorix", "type": "PERSON", "aliases": [], "source_ids": ["e4"], "relevant": True},
    ]
    relationships = [
        {"entity_a": "King Galbatorix", "entity_b": "Eragon", "cooccurrence_count": 120},
        {"entity_a": "King Galbatorix", "entity_b": "Brom", "cooccurrence_count": 9},
        {"entity_a": "King Galbatorix", "entity_b": "Murtagh", "cooccurrence_count": 7},
    ]
    out_entities = _canonicalize_role_entities(
        entities, relationships,
        role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS,
    )
    galbatorix = next(e for e in out_entities if e["canonical_name"] == "King Galbatorix")
    assert galbatorix["type"] == "PERSON"
    assert galbatorix["relevant"] is True
    eragon = next(e for e in out_entities if e["canonical_name"] == "Eragon")
    assert eragon["aliases"] == []


def test_apply_entity_overrides_force_type_exclude_and_merge():
    entities = [
        {"canonical_name": "Arobynn", "type": "PLACE", "aliases": [], "source_ids": ["a"], "relevant": True},
        {"canonical_name": "Arobynn Hamel", "type": "PERSON", "aliases": [], "source_ids": ["b"], "relevant": True},
        {"canonical_name": "King's Champion", "type": "PERSON", "aliases": [], "source_ids": ["c"], "relevant": True},
    ]
    relationships = [
        {"entity_a": "Arobynn", "entity_b": "Celaena", "cooccurrence_count": 4},
        {"entity_a": "King's Champion", "entity_b": "Celaena", "cooccurrence_count": 8},
    ]
    overrides = {
        "Arobynn": {"merge_into": "Arobynn Hamel"},
        "King's Champion": {"exclude": True, "force_type": "OTHER"},
    }

    out_entities, out_relationships, merge_map = _apply_entity_overrides(
        entities, relationships, overrides
    )
    assert merge_map == {"Arobynn": "Arobynn Hamel"}
    assert all(e["canonical_name"] != "Arobynn" for e in out_entities)
    merged_target = next(e for e in out_entities if e["canonical_name"] == "Arobynn Hamel")
    assert "Arobynn" in merged_target["aliases"]
    role_entity = next(e for e in out_entities if e["canonical_name"] == "King's Champion")
    assert role_entity["relevant"] is False
    assert role_entity["type"] == "OTHER"
    assert all(rel["entity_a"] != "Arobynn" and rel["entity_b"] != "Arobynn" for rel in out_relationships)


def test_classify_entities_accepts_geo_keywords_param():
    """classify_entities should accept optional geo_keywords without error."""
    from scripts.entity_classification import classify_entities
    entities = [{"canonical_name": "Arendelle", "type": "PLACE", "relevant": True, "aliases": [], "source_ids": []}]
    result = classify_entities(entities, {}, geo_keywords=frozenset({"glacier"}))
    assert isinstance(result, list)


def test_classify_entities_accepts_concept_keywords_param():
    """classify_entities should return OTHER for entities matching concept_keywords."""
    from scripts.entity_classification import classify_entities
    entities = [{"canonical_name": "wyrdmark", "type": "OTHER", "relevant": True, "aliases": [], "source_ids": []}]
    result = classify_entities(entities, {}, concept_keywords=frozenset({"wyrdmark"}))
    assert result[0]["type"] == "OTHER"


# --- STU-267: compound role nouns and role+surname ---

def test_is_role_entity_name_recognizes_compound_role_noun():
    """'Royal Guard' and 'Head Guard' should be recognized via token membership."""
    assert _is_role_entity_name("Royal Guard", role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS) is True
    assert _is_role_entity_name("Head Guard", role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS) is True
    assert _is_role_entity_name("royal assassin", role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS) is True


def test_is_role_entity_name_does_not_flag_proper_compound_without_role_token():
    """Compound names with no role word token should not be recognized as role entities."""
    assert _is_role_entity_name("Roland Havilliard", role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS) is False
    assert _is_role_entity_name("Nehemia Ytger", role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS) is False


def test_is_role_entity_name_keeps_fully_named_person_with_title():
    """A title in front of a full personal name ('Captain Elias Thorn') does not
    make the entity a role title: the two-token head noun is a real name, and
    role-canonicalizing it would merge the character into whichever PERSON it
    co-occurs with most. 'Captain Westfall' (single name token) still qualifies."""
    assert _is_role_entity_name("Captain Elias Thorn", role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS) is False
    assert _is_role_entity_name("Captain Westfall", role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS) is True


def test_canonicalize_role_entities_does_not_swallow_titled_full_name():
    """Regression: a canonical 'Captain <First> <Last>' with a dominant
    co-occurrence partner must NOT be merged into that partner."""
    entities = [
        {"canonical_name": "Mira Vale", "type": "PERSON", "aliases": [], "source_ids": ["e1"], "relevant": True},
        {"canonical_name": "Captain Elias Thorn", "type": "PERSON",
         "aliases": ["Elias Thorn"], "source_ids": ["e2"], "relevant": True},
    ]
    relationships = [
        {"entity_a": "Captain Elias Thorn", "entity_b": "Mira Vale", "cooccurrence_count": 14},
    ]

    out_entities = _canonicalize_role_entities(
        entities, relationships,
        role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS,
    )
    names = {e["canonical_name"] for e in out_entities}
    assert names == {"Mira Vale", "Captain Elias Thorn"}
    thorn = next(e for e in out_entities if e["canonical_name"] == "Captain Elias Thorn")
    assert thorn["relevant"] is True
    assert thorn["type"] == "PERSON"


# --- STU-431: title-only characters must survive role canonicalization ---

def test_canonicalize_role_entities_keeps_title_only_character_with_broad_cooccurrence():
    """A role-named entity that fails the merge but co-occurs with ≥3 distinct
    PERSONs is a real character known only by title (e.g. King of Adarlan) —
    it must stay PERSON/relevant, not be flipped to OTHER/ignored."""
    entities = [
        {"canonical_name": "Celaena", "type": "PERSON", "aliases": [], "source_ids": ["e1"], "relevant": True},
        {"canonical_name": "Nehemia", "type": "PERSON", "aliases": [], "source_ids": ["e2"], "relevant": True},
        {"canonical_name": "Cain", "type": "PERSON", "aliases": [], "source_ids": ["e3"], "relevant": True},
        {"canonical_name": "King of Adarlan", "type": "PERSON", "aliases": [], "source_ids": ["e4"], "relevant": True},
    ]
    # Top candidate (46) does not double the second (29) → merge correctly fails.
    relationships = [
        {"entity_a": "Celaena", "entity_b": "King of Adarlan", "cooccurrence_count": 46},
        {"entity_a": "King of Adarlan", "entity_b": "Nehemia", "cooccurrence_count": 29},
        {"entity_a": "Cain", "entity_b": "King of Adarlan", "cooccurrence_count": 27},
    ]

    out_entities = _canonicalize_role_entities(
        entities, relationships,
        role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS,
    )
    king = next(e for e in out_entities if e["canonical_name"] == "King of Adarlan")
    assert king["relevant"] is True
    assert king["type"] == "PERSON"


def test_canonicalize_role_entities_ignores_unmerged_role_with_narrow_cooccurrence():
    """A role-named entity that fails the merge and co-occurs with <3 distinct
    PERSONs stays ignored (OTHER/relevant=False) — likely a noise fragment."""
    entities = [
        {"canonical_name": "Celaena", "type": "PERSON", "aliases": [], "source_ids": ["e1"], "relevant": True},
        {"canonical_name": "Nehemia", "type": "PERSON", "aliases": [], "source_ids": ["e2"], "relevant": True},
        {"canonical_name": "Head Guard", "type": "PERSON", "aliases": [], "source_ids": ["e3"], "relevant": True},
    ]
    # Merge fails (4 < 2×3) and only 2 distinct persons → still ignored.
    relationships = [
        {"entity_a": "Head Guard", "entity_b": "Celaena", "cooccurrence_count": 4},
        {"entity_a": "Head Guard", "entity_b": "Nehemia", "cooccurrence_count": 3},
    ]

    out_entities = _canonicalize_role_entities(
        entities, relationships,
        role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS,
    )
    guard = next(e for e in out_entities if e["canonical_name"] == "Head Guard")
    assert guard["relevant"] is False
    assert guard["type"] == "OTHER"


def test_canonicalize_role_entities_marks_compound_role_noun_as_other():
    """'Royal Guard' with no matching PERSON should be marked OTHER/irrelevant."""
    entities = [
        {"canonical_name": "Celaena", "type": "PERSON", "aliases": [], "source_ids": ["e1"], "relevant": True},
        {"canonical_name": "Royal Guard", "type": "PERSON", "aliases": [], "source_ids": ["e2"], "relevant": True},
    ]
    relationships = []  # no relational support

    out_entities = _canonicalize_role_entities(
        entities, relationships,
        role_words=_ROLE_WORDS, role_patterns=_ROLE_PATTERNS,
    )
    royal_guard = next(e for e in out_entities if e["canonical_name"] == "Royal Guard")
    assert royal_guard["relevant"] is False
    assert royal_guard["type"] == "OTHER"


def test_normalize_geo_suffix_retags_person_to_place():
    """Name token 'mountains' is a geo-suffix → PERSON retags to PLACE."""
    entity = {
        "canonical_name": "White Fang Mountains",
        "type": "PERSON",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(entity, {}, geo_suffixes=_GEO_SUFFIXES)
    assert new_type == "PLACE"


def test_normalize_geo_suffix_single_word_place():
    """Name containing geo-suffix token 'sea' → PERSON retags to PLACE."""
    entity = {
        "canonical_name": "Frostmere Sea",
        "type": "PERSON",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(entity, {}, geo_suffixes=_GEO_SUFFIXES)
    assert new_type == "PLACE"


def test_normalize_geo_suffix_retags_event_to_place():
    """Name token 'desert' is a geo-suffix → EVENT mis-tag retags to PLACE (STU-498, Red Desert)."""
    entity = {
        "canonical_name": "Red Desert",
        "type": "EVENT",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(entity, {}, geo_suffixes=_GEO_SUFFIXES)
    assert new_type == "PLACE"


def test_normalize_concept_name_retags_place_to_other():
    """A concept keyword in the name → OTHER, even when NER mis-tagged it PLACE (STU-498, Wyrd)."""
    entity = {
        "canonical_name": "Wyrd",
        "type": "PLACE",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(entity, {}, concept_keywords=frozenset({"wyrd"}))
    assert new_type == "OTHER"


def test_normalize_bare_honorific_retags_place_to_person():
    """STU-741: a bare honorific noun names a person, whatever the extractor tagged it."""
    entity = {
        "canonical_name": "Emperor",
        "type": "PLACE",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(
        entity, {}, person_cue_words=frozenset({"emperor", "majesty"}),
    )
    assert new_type == "PERSON"


def test_normalize_possessive_honorific_phrase_retags_place_to_person():
    """STU-741: 'His Majesty' is a form of address, not a place ('Emperor'/'His Majesty', Oz)."""
    entity = {
        "canonical_name": "His Majesty",
        "type": "PLACE",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(
        entity, {},
        person_cue_words=frozenset({"emperor", "majesty"}),
        pronouns=frozenset({"his", "her", "their"}),
    )
    assert new_type == "PERSON"


def test_normalize_possessive_phrase_without_honorific_stays_place():
    """The possessive-phrase rule requires a person cue as the second token."""
    entity = {
        "canonical_name": "His Landing",
        "type": "PLACE",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(
        entity, {},
        person_cue_words=frozenset({"emperor", "majesty"}),
        pronouns=frozenset({"his", "her", "their"}),
    )
    assert new_type == "PLACE"


def test_normalize_generic_place_name_suppressed_to_other():
    """STU-741: a name made only of place-cue vocabulary ('Palace') names a category, not a place."""
    entity = {
        "canonical_name": "Palace",
        "type": "PLACE",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(
        entity, {}, place_cue_words=frozenset({"palace", "city"}),
    )
    assert new_type == "OTHER"


def test_normalize_named_place_with_cue_word_is_not_suppressed():
    """A real place name ('Emerald City', 'Royal Palace of Oz') keeps a non-cue token."""
    entity = {
        "canonical_name": "Emerald City",
        "type": "PLACE",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(
        entity, {}, place_cue_words=frozenset({"palace", "city"}),
    )
    assert new_type == "PLACE"

    entity2 = {
        "canonical_name": "Royal Palace of Oz",
        "type": "PLACE",
        "source_ids": [],
        "aliases": [],
    }
    new_type2 = _normalize_entity_type(
        entity2, {}, place_cue_words=frozenset({"palace", "city"}),
    )
    assert new_type2 == "PLACE"


def test_normalize_no_false_positive_on_plain_person_name():
    """Name with no geo-suffix tokens stays PERSON."""
    entity = {
        "canonical_name": "Blade",
        "type": "PERSON",
        "source_ids": [],
        "aliases": [],
    }
    new_type = _normalize_entity_type(entity, {})
    assert new_type == "PERSON"


def test_normalize_entity_type_retags_place_to_person_when_source_ids_in_persons_full():
    """PLACE entity whose source_ids include a persons_full entry (≥3 mentions) → PERSON.

    Covers the Arobynn Hamel case: merge creates type=PLACE because a bare first-name
    was extracted as PLACE, but the canonical entity has a persons_full source_id with
    many mentions.
    """
    persons_full = _pf({
        "entity_017": {
            "mentions_by_chapter": {
                "ch01": ["Arobynn Hamel trained her.", "Arobynn watched from the shadows."],
                "ch02": ["She had not seen Arobynn since the river."],
            }
        }
    })
    places_full = _pf({
        "entity_018": {
            "mentions_by_chapter": {
                "ch05": ["found her half-submerged on the banks of a frozen river near Arobynn"],
            }
        }
    })
    entity = {
        "canonical_name": "Arobynn Hamel",
        "type": "PLACE",
        "source_ids": ["entity_017", "entity_018"],
        "aliases": [],
    }
    new_type = _normalize_entity_type(entity, {"PERSON": persons_full, "PLACE": places_full})
    assert new_type == "PERSON"


def test_normalize_entity_type_no_false_retag_when_persons_full_mentions_are_sparse():
    """PLACE entity with only 1 persons_full mention stays PLACE (noise, not a real person)."""
    persons_full = _pf({
        "entity_noise": {
            "mentions_by_chapter": {
                "ch01": ["A figure called Arobynn passed by."],
            }
        }
    })
    entity = {
        "canonical_name": "Arobynn",
        "type": "PLACE",
        "source_ids": ["entity_noise"],
        "aliases": [],
    }
    new_type = _normalize_entity_type(entity, {"PERSON": persons_full})
    assert new_type == "PLACE"


def test_normalize_entity_type_accepts_geo_suffixes_kwarg():
    entity = {"canonical_name": "Iron Mountains", "type": "PERSON", "source_ids": []}
    result = _normalize_entity_type(
        entity, {}, {}, {}, {},
        geo_suffixes=frozenset({"mountains"}),
    )
    assert result == "PLACE"


def test_normalize_entity_type_geo_suffixes_empty_does_not_retag():
    entity = {"canonical_name": "Iron Mountains", "type": "PERSON", "source_ids": []}
    result = _normalize_entity_type(
        entity, {}, {}, {}, {},
        geo_suffixes=frozenset(),
    )
    # Without geo_suffixes hint, the PERSON entity should NOT be retagged
    assert result == "PERSON"


def test_is_role_entity_name_empty_role_words_returns_false():
    assert _is_role_entity_name("captain", role_words=frozenset(), role_patterns=()) is False


def test_classify_entities_empty_concept_keywords_does_not_crash():
    entities = [{"canonical_name": "Magic", "type": "OTHER", "source_ids": [], "relevant": True}]
    result = classify_entities(entities, {}, concept_keywords=frozenset())
    assert result[0]["importance"] in ("principal", "secondary", "figurant", "ignored")


# ---------------------------------------------------------------------------
# STU-282 — _filter_intra_entity_relationships
# ---------------------------------------------------------------------------



def test_filter_intra_entity_drops_canonical_alias_pair():
    """canonical ↔ alias of the same entity must be dropped."""
    entities = [
        {"canonical_name": "Chaol Westfall", "aliases": ["Captain Westfall", "Chaol"], "type": "PERSON"},
        {"canonical_name": "Celaena Sardothien", "aliases": ["Laena"], "type": "PERSON"},
    ]
    relationships = [
        {"entity_a": "Chaol Westfall", "entity_b": "Captain Westfall", "cooccurrence_count": 12},
    ]
    assert _filter_intra_entity_relationships(entities, relationships) == []


def test_filter_intra_entity_drops_alias_alias_pair():
    """Two aliases of the same entity must be dropped."""
    entities = [
        {"canonical_name": "Dorian Havilliard", "aliases": ["Crown Prince", "Dorian"], "type": "PERSON"},
    ]
    relationships = [
        {"entity_a": "Crown Prince", "entity_b": "Dorian", "cooccurrence_count": 8},
    ]
    assert _filter_intra_entity_relationships(entities, relationships) == []


def test_filter_intra_entity_keeps_cross_entity_pair():
    """Relationship between two different entities must be kept."""
    entities = [
        {"canonical_name": "Chaol Westfall", "aliases": ["Captain Westfall"], "type": "PERSON"},
        {"canonical_name": "Celaena Sardothien", "aliases": ["Laena"], "type": "PERSON"},
    ]
    rel = {"entity_a": "Chaol Westfall", "entity_b": "Celaena Sardothien", "cooccurrence_count": 30}
    result = _filter_intra_entity_relationships(entities, [rel])
    assert result == [rel]


def test_filter_intra_entity_keeps_unknown_name():
    """If one name is not in the entity list, the relationship passes through."""
    entities = [
        {"canonical_name": "Chaol Westfall", "aliases": ["Captain Westfall"], "type": "PERSON"},
    ]
    rel = {"entity_a": "Chaol Westfall", "entity_b": "UnknownEntity", "cooccurrence_count": 5}
    result = _filter_intra_entity_relationships(entities, [rel])
    assert result == [rel]


# STU-285 — _build_alias_merge_map

def test_build_alias_merge_map_maps_canonical_to_itself():
    entities = [{"canonical_name": "Chaol Westfall", "aliases": []}]
    result = _build_alias_merge_map(entities)
    assert result["Chaol Westfall"] == "Chaol Westfall"


def test_build_alias_merge_map_maps_aliases_to_canonical():
    entities = [{"canonical_name": "Chaol Westfall", "aliases": ["Chaol", "Captain Westfall"]}]
    result = _build_alias_merge_map(entities)
    assert result["Chaol"] == "Chaol Westfall"
    assert result["Captain Westfall"] == "Chaol Westfall"


def test_build_alias_merge_map_multiple_entities():
    entities = [
        {"canonical_name": "Celaena Sardothien", "aliases": ["Laena"]},
        {"canonical_name": "Chaol Westfall", "aliases": ["Chaol"]},
    ]
    result = _build_alias_merge_map(entities)
    assert result["Laena"] == "Celaena Sardothien"
    assert result["Chaol"] == "Chaol Westfall"
    assert len(result) == 4  # 2 canonicals + 2 aliases


def test_build_alias_merge_map_skips_empty_canonical():
    entities = [{"canonical_name": "", "aliases": ["Ghost"]}]
    result = _build_alias_merge_map(entities)
    assert result == {}


def test_build_alias_merge_map_skips_empty_aliases():
    entities = [{"canonical_name": "Dorian", "aliases": ["", None]}]
    result = _build_alias_merge_map(entities)
    assert "Dorian" in result
    assert "" not in result
    assert None not in result


# STU-285 — alias canonicalization + dedup integration

def test_alias_canonicalization_deduplicates_relationships():
    """Three alias spellings of the same character-pair collapse to one entry."""
    from scripts.entity_classification import _rewrite_relationships

    entities = [
        {"canonical_name": "Chaol Westfall", "aliases": ["Chaol", "Captain Westfall"]},
        {"canonical_name": "Celaena Sardothien", "aliases": ["Laena", "Celaena"]},
    ]
    relationships = [
        {"entity_a": "Captain Westfall", "entity_b": "Celaena", "cooccurrence_count": 3},
        {"entity_a": "Chaol", "entity_b": "Laena", "cooccurrence_count": 7},
        {"entity_a": "Chaol Westfall", "entity_b": "Celaena Sardothien", "cooccurrence_count": 10},
    ]
    alias_map = _build_alias_merge_map(entities)
    result = _rewrite_relationships(relationships, alias_map)

    assert len(result) == 1
    assert result[0]["entity_a"] == "Celaena Sardothien"
    assert result[0]["entity_b"] == "Chaol Westfall"
    assert result[0]["cooccurrence_count"] == 20  # 3 + 7 + 10


def test_alias_canonicalization_drops_self_relations():
    """A relationship where both sides are aliases of the same entity is dropped."""
    from scripts.entity_classification import _rewrite_relationships

    entities = [
        {"canonical_name": "Dorian Havilliard", "aliases": ["Crown Prince", "Prince Dorian"]},
    ]
    relationships = [
        {"entity_a": "Crown Prince", "entity_b": "Dorian Havilliard", "cooccurrence_count": 5},
    ]
    alias_map = _build_alias_merge_map(entities)
    result = _rewrite_relationships(relationships, alias_map)
    assert result == []


# --- _load_type_corrections ---

def test_load_type_corrections_returns_empty_when_no_file(tmp_path):
    result = _load_type_corrections(tmp_path)
    assert result == {}


def test_load_type_corrections_reads_file(tmp_path):
    data = [
        {"cluster_id": "c1", "name": "Arobynn", "from": "PLACE", "to": "PERSON"},
        {"cluster_id": "c2", "name": "Sam Hamel", "from": "ORG", "to": "PERSON"},
    ]
    (tmp_path / "entity_type_corrections.json").write_text(json.dumps(data))
    result = _load_type_corrections(tmp_path)
    assert result == {"arobynn": "PERSON", "sam hamel": "PERSON"}


# --- _apply_llm_type_corrections ---

def test_apply_llm_corrections_by_canonical_name():
    entities = [{"canonical_name": "Arobynn", "type": "PLACE", "aliases": []}]
    corrections_map = {"arobynn": "PERSON"}
    _apply_llm_type_corrections(entities, corrections_map)
    assert entities[0]["type"] == "PERSON"


def test_apply_llm_corrections_by_alias():
    # canonical_name does NOT match, but alias does
    entities = [{"canonical_name": "Arobynn Hamel", "type": "PLACE", "aliases": ["Arobynn"]}]
    corrections_map = {"arobynn": "PERSON"}
    _apply_llm_type_corrections(entities, corrections_map)
    assert entities[0]["type"] == "PERSON"


def test_apply_llm_corrections_no_match():
    entities = [{"canonical_name": "Dorian", "type": "PERSON", "aliases": []}]
    corrections_map = {"arobynn": "PERSON"}
    _apply_llm_type_corrections(entities, corrections_map)
    assert entities[0]["type"] == "PERSON"  # unchanged


def test_apply_llm_corrections_no_op_when_type_already_matches():
    entities = [{"canonical_name": "Arobynn", "type": "PERSON", "aliases": []}]
    corrections_map = {"arobynn": "PERSON"}  # type already PERSON
    _apply_llm_type_corrections(entities, corrections_map)
    assert entities[0]["type"] == "PERSON"  # unchanged, not re-set


@pytest.fixture
def classification_tmp_env(tmp_path):
    """Set up a minimal processing environment for run_studio_mode integration tests.

    Returns (tmp_path, processing_dir) with empty entity files and
    entity_type_corrections.json containing Arobynn PLACE→PERSON.
    """
    import json as _json
    processing_dir = tmp_path / "processing_output" / "testbook"
    processing_dir.mkdir(parents=True)
    (processing_dir / "entity_type_corrections.json").write_text(
        _json.dumps([{"name": "Arobynn", "from": "PLACE", "to": "PERSON"}])
    )
    for fname, key in [("persons_full.json", "persons_full"),
                       ("places_full.json", "places_full"),
                       ("orgs_full.json", "orgs_full"),
                       ("events_full.json", "events_full")]:
        (processing_dir / fname).write_text(_json.dumps({key: {}}))
    book_file = tmp_path / "books" / "testbook.epub"
    book_file.parent.mkdir(parents=True)
    book_file.touch()
    return tmp_path, processing_dir


def test_corrections_lower_priority_than_entity_overrides(monkeypatch, classification_tmp_env):
    """LLM correction says PERSON; manual override force_type=PLACE wins."""
    import io
    import json
    import yaml
    from scripts.entity_classification import run_studio_mode

    tmp_path, processing_dir = classification_tmp_env
    book_file = tmp_path / "books" / "testbook.epub"

    book_yaml = yaml.dump({
        "file_path": str(book_file),
        "entity_overrides": {"Arobynn": {"force_type": "PLACE"}},
    })
    entities = [
        {"canonical_name": "Arobynn", "type": "PLACE", "aliases": [], "source_ids": [], "relevant": True}
    ]
    payload = {
        "additional_context": book_yaml,
        "previous_outputs": {
            "alias-resolution": {"entities": entities, "narrator": None},
            "relationship-extraction": {
                "entities": entities, "relationships": [], "stats": {}, "narrator": None,
            },
        },
        "all_stage_outputs": {},
    }
    monkeypatch.setattr(
        "sys.stdin",
        io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()), encoding="utf-8"),
    )
    captured = io.StringIO()
    monkeypatch.setattr("sys.stdout", captured)
    run_studio_mode()

    result = json.loads(captured.getvalue())
    arobynn = next(e for e in result["entities"] if e["canonical_name"] == "Arobynn")
    assert arobynn["type"] == "PLACE", f"Expected PLACE (manual override wins), got {arobynn['type']}"


def test_run_studio_mode_applies_corrections_file(monkeypatch, classification_tmp_env):
    """Integration: entity_type_corrections.json present → type corrected in output."""
    import io
    import json
    import yaml
    from scripts.entity_classification import run_studio_mode

    tmp_path, processing_dir = classification_tmp_env
    book_file = tmp_path / "books" / "testbook.epub"

    book_yaml = yaml.dump({"file_path": str(book_file)})
    entities = [
        {"canonical_name": "Arobynn", "type": "PLACE", "aliases": [], "source_ids": [], "relevant": True}
    ]
    payload = {
        "additional_context": book_yaml,
        "previous_outputs": {
            "alias-resolution": {"entities": entities, "narrator": None},
            "relationship-extraction": {
                "entities": entities,
                "relationships": [],
                "stats": {},
                "narrator": None,
            },
        },
        "all_stage_outputs": {},
    }

    monkeypatch.setattr(
        "sys.stdin",
        io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()), encoding="utf-8"),
    )
    captured = io.StringIO()
    monkeypatch.setattr("sys.stdout", captured)

    run_studio_mode()

    result = json.loads(captured.getvalue())
    arobynn = next(e for e in result["entities"] if e["canonical_name"] == "Arobynn")
    assert arobynn["type"] == "PERSON", f"Expected PERSON, got {arobynn['type']}"


def test_merged_entity_alias_resolution_block_round_trips_through_bundle(tmp_path):
    """STU-285/STU-447: alias-resolution stamps an `alias_resolution` provenance
    block onto merged PERSON entities. It flows through classify_entities'
    `enriched = {**entity, ...}` into ClassifiedEntity(**e) and must NOT raise —
    and must survive the entities_classified.json round-trip so write-registry's
    resume path preserves audit provenance. The smoke fixture never merges
    (merges_applied: 0), so this path is otherwise untested."""
    from wiki_creator import studio_io
    from wiki_creator.types import ClassifiedBundle, ClassifiedEntity

    enriched = {
        "canonical_name": "Celaena Sardothien",
        "type": "PERSON",
        "aliases": ["Lillian Gordaina"],
        "source_ids": ["e001", "e099"],
        "relevant": True,
        "alias_resolution": {
            "merged_from": ["Lillian Gordaina"],
            "evidence": [{"method": "reveal", "confidence": "high", "snippet": "..."}],
            "confidence": "high",
            "method": "reveal",
        },
        "total_mentions": 42,
        "chapters_present": 8,
        "importance": "principal",
    }

    # Constructing ClassifiedEntity(**enriched) is the exact call at
    # entity_classification.py that crashed before alias_resolution was added.
    bundle = ClassifiedBundle(entities=[ClassifiedEntity(**enriched)])
    path = tmp_path / "entities_classified.json"
    studio_io.save_artifact(path, bundle, ClassifiedBundle)
    loaded = studio_io.load_artifact(path, ClassifiedBundle)

    assert loaded.entities[0].alias_resolution == enriched["alias_resolution"]


def test_unmerged_entity_omits_alias_resolution(tmp_path):
    """Non-merged entities carry no alias_resolution key; the optional field
    defaults to None and still validates."""
    from wiki_creator import studio_io
    from wiki_creator.types import ClassifiedBundle, ClassifiedEntity

    entity = ClassifiedEntity(
        canonical_name="Chaol", type="PERSON", total_mentions=10,
        chapters_present=4, importance="secondary",
    )
    path = tmp_path / "entities_classified.json"
    studio_io.save_artifact(path, ClassifiedBundle(entities=[entity]), ClassifiedBundle)
    loaded = studio_io.load_artifact(path, ClassifiedBundle)
    assert loaded.entities[0].alias_resolution is None


# --- notability config (STU-509) ---

_MENTIONS = [(f"P{i}", "PERSON", n) for i, n in enumerate([100, 50, 20, 10, 5, 2, 1, 1, 0, 0])]


def test_percentiles_are_configurable():
    strict = compute_thresholds(_MENTIONS, {"percentiles": {"principal": 0.50}})
    default = compute_thresholds(_MENTIONS)
    assert (
        strict["PERSON"]["principal"]["min_mentions"]
        < default["PERSON"]["principal"]["min_mentions"]
    ), "lowering the principal percentile must lower the principal threshold"


def test_min_entities_for_percentile_is_configurable():
    two = [("A", "PLACE", 4), ("B", "PLACE", 3)]
    # Default (4) → too few for percentiles → absolute fallback.
    assert compute_thresholds(two)["PLACE"]["principal"]["min_mentions"] == 20
    # Lowered to 2 → percentiles apply, cut from the 2-value distribution.
    assert compute_thresholds(two, {"min_entities_for_percentile": 2})["PLACE"]["principal"][
        "min_mentions"
    ] == 3


def test_fallback_absolute_is_configurable():
    two = [("A", "PLACE", 4), ("B", "PLACE", 3)]
    t = compute_thresholds(two, {"fallback_absolute": {"principal": 99}})
    assert t["PLACE"]["principal"]["min_mentions"] == 99
    assert t["PLACE"]["secondary"]["min_mentions"] == 10, "unset tiers keep their default"


# The same character (60 mentions, 5 chapters) in two tomes of one series:
# tome A is lead-heavy with a long figurant tail, tome B is a balanced choral cast.
_TOME_A = [("X", "PERSON", 60), ("Lead1", "PERSON", 70), ("Lead2", "PERSON", 80)] + [
    (f"F{i}", "PERSON", 2) for i in range(40)
]
_TOME_B = [("X", "PERSON", 60)] + [(f"C{i}", "PERSON", n) for i, n in enumerate(range(65, 140, 5))]


def test_percentile_strategy_gives_one_character_different_tiers_across_tomes():
    """The defect STU-509 documents: percentile tiers are relative to each book."""
    a = assign_importance("PERSON", 60, 5, compute_thresholds(_TOME_A))
    b = assign_importance("PERSON", 60, 5, compute_thresholds(_TOME_B))
    assert (a, b) == ("principal", "figurant")


def test_absolute_strategy_stabilizes_tiers_across_tomes():
    """STU-509 acceptance: absolute thresholds mean the same thing in every tome."""
    cfg = {
        "strategy": "absolute",
        "fallback_absolute": {"principal": 50, "secondary": 10, "figurant": 3},
    }
    ta = compute_thresholds(_TOME_A, cfg)
    tb = compute_thresholds(_TOME_B, cfg)
    assert ta == tb, "absolute thresholds must not depend on the book's own distribution"
    assert assign_importance("PERSON", 60, 5, ta) == assign_importance("PERSON", 60, 5, tb) == "principal"


def test_event_has_a_working_absolute_threshold_path():
    """STU-509 acceptance: EVENT must not silently collapse to figurant."""
    counts = [("Duel", "EVENT", 8), ("Feast", "EVENT", 3), ("Raid", "EVENT", 1)]
    cfg = {"per_type": {"EVENT": {"strategy": "absolute", "principal": 5, "secondary": 2, "figurant": 1}}}
    t = compute_thresholds(counts, cfg)
    assert assign_importance("EVENT", 8, 3, t) == "principal"
    assert assign_importance("EVENT", 3, 2, t) == "secondary"
    assert assign_importance("EVENT", 1, 1, t) == "figurant"


def test_per_type_override_leaves_other_types_on_the_default_strategy():
    counts = _MENTIONS + [("Duel", "EVENT", 8), ("Feast", "EVENT", 3), ("Raid", "EVENT", 1)]
    cfg = {"per_type": {"EVENT": {"strategy": "absolute", "principal": 5}}}
    t = compute_thresholds(counts, cfg)
    assert t["EVENT"]["principal"]["min_mentions"] == 5
    assert t["PERSON"] == compute_thresholds(_MENTIONS)["PERSON"]


def test_min_chapters_gate_demotes_a_single_chapter_character():
    """STU-509 acceptance: min_chapters actually influences the tier."""
    cfg = {
        "per_type": {
            "PERSON": {
                "strategy": "absolute",
                "principal": {"min_mentions": 50, "min_chapters": 15},
                "secondary": {"min_mentions": 10, "min_chapters": 3},
                "figurant": {"min_mentions": 3},
            }
        }
    }
    t = compute_thresholds(_MENTIONS, cfg)
    # 60 mentions but confined to 2 chapters: fails principal AND secondary chapter gates.
    assert assign_importance("PERSON", 60, 2, t) == "figurant"
    # Same mentions, spread across the book.
    assert assign_importance("PERSON", 60, 20, t) == "principal"


def test_min_chapters_absent_never_binds():
    t = compute_thresholds(_MENTIONS, {"per_type": {"PERSON": {"strategy": "absolute", "principal": 50}}})
    assert assign_importance("PERSON", 60, 1, t) == "principal"


def test_classify_entities_defaults_match_no_config():
    entities = [
        {"canonical_name": n, "type": "PERSON", "source_ids": [f"e{i}"], "relevant": True}
        for i, n in enumerate(["A", "B", "C", "D"])
    ]
    persons = _pf({
        f"e{i}": {"type": "PERSON", "raw_mentions": [n], "mentions_by_chapter": {"C01": ["x"] * (i + 1)}}
        for i, n in enumerate(["A", "B", "C", "D"])
    })
    assert classify_entities(entities, {"PERSON": persons}) == classify_entities(
        entities, {"PERSON": persons}, notability={}
    )


def test_notability_present_but_empty_yields_defaults():
    """`notability:` with no body parses to None, not {} — must not crash."""
    assert yaml.safe_load("notability:\n").get("notability") is None
    assert compute_thresholds(_MENTIONS, None) == compute_thresholds(_MENTIONS)


def test_notability_scalar_is_rejected_not_silently_defaulted():
    """`thresholds: auto` renamed in place yields `notability: auto` — a config that
    looks meaningful must not silently resolve to the defaults."""
    with pytest.raises(ValueError, match="must be a mapping"):
        compute_thresholds(_MENTIONS, "auto")


# --- Offstage names (STU-716) ---

_MOCK_TURTLE_CHAPTER = (
    "The Mock Turtle sighed deeply. “The master was an old Turtle—we used to "
    "call him Tortoise—”\n\n"
    "“We called him Tortoise because he taught us,” said the Mock Turtle."
)


def _offstage_entities() -> tuple[list[dict], dict]:
    entities = [
        {"canonical_name": "Tortoise", "type": "PERSON", "source_ids": ["e1"], "relevant": True},
        {"canonical_name": "Mock Turtle", "type": "PERSON", "source_ids": ["e2"], "relevant": True},
    ]
    persons = _pf({
        "e1": {"type": "PERSON", "raw_mentions": ["Tortoise"],
               "mentions_by_chapter": {"C01": ["a", "b", "c"]}},
        "e2": {"type": "PERSON", "raw_mentions": ["Mock Turtle"],
               "mentions_by_chapter": {"C01": ["a", "b"]}},
    })
    return entities, {"PERSON": persons}


def test_a_name_only_spoken_about_is_flagged_offstage():
    entities, registries = _offstage_entities()
    enriched = classify_entities(
        entities, registries, chapter_texts={"C01": _MOCK_TURTLE_CHAPTER}
    )
    by_name = {e["canonical_name"]: e for e in enriched}
    assert by_name["Tortoise"]["offstage"] is True
    assert by_name["Mock Turtle"]["offstage"] is False


def test_offstage_caps_importance_at_figurant():
    entities, registries = _offstage_entities()
    thresholds = {"per_type": {"PERSON": {"principal": 1, "secondary": 1, "figurant": 1}},
                  "strategy": "absolute"}
    enriched = classify_entities(
        entities, registries, notability=thresholds,
        chapter_texts={"C01": _MOCK_TURTLE_CHAPTER},
    )
    by_name = {e["canonical_name"]: e for e in enriched}
    assert by_name["Tortoise"]["importance"] == "figurant"
    assert by_name["Mock Turtle"]["importance"] == "principal"


def test_without_chapter_text_nothing_is_offstage():
    """The signal reads the text the mentions came from; absent it, tiers stand."""
    entities, registries = _offstage_entities()
    enriched = classify_entities(entities, registries)
    assert all(e["offstage"] is False for e in enriched)


# --- Multi-word names counted in the chapter text (STU-2277) ---


def _classify_one(name, aliases, raw, extracted, chapter_texts, **kwargs) -> dict:
    entity = {"canonical_name": name, "aliases": aliases, "type": "PERSON",
              "source_ids": ["e1"], "relevant": True}
    persons = _pf({"e1": {"raw_mentions": [raw], "mentions_by_chapter": extracted}})
    return classify_entities(
        [entity], {"PERSON": persons}, chapter_texts=chapter_texts, **kwargs
    )[0]


_SHAGGY_TEXT = {"C01": "The shaggy man sat. " * 12, "C02": "So did the shaggy\nman. " * 8,
                "C03": "Nobody came."}


def test_multi_word_name_counts_its_lowercase_mentions_in_the_text():
    e = _classify_one("Shaggy Man", [], "Shaggy Man", {"C01": ["a", "b"]}, _SHAGGY_TEXT)
    assert (e["total_mentions"], e["chapters_present"]) == (20, 2)


def test_overlapping_aliases_count_one_occurrence_once():
    e = _classify_one(
        "The Shaggy Man", ["Shaggy Man"], "Shaggy Man", {"C01": ["a", "b"]}, _SHAGGY_TEXT
    )
    assert (e["total_mentions"], e["chapters_present"]) == (20, 2)


def test_multi_word_name_matches_whole_words_only():
    e = _classify_one("Shaggy Man", [], "Shaggy Man", {}, {"C01": "A shaggy mane. Unshaggy man."})
    assert e["total_mentions"] == 0


@pytest.mark.parametrize("name", ["King", "The King"])
def test_one_word_name_keeps_its_extracted_count(name):
    e = _classify_one(
        name, [], name, {"C01": ["a", "b"]}, {"C01": "the king " * 20, "C02": "The King."},
        determiners=_EN["determiners"],
    )
    assert (e["total_mentions"], e["chapters_present"]) == (2, 1)


def test_one_word_alias_adds_its_extracted_count_to_the_text_count():
    entity = {"canonical_name": "Shaggy Man", "aliases": ["Shags"], "type": "PERSON",
              "source_ids": ["e1", "e2"], "relevant": True}
    persons = _pf({
        "e1": {"raw_mentions": ["Shaggy Man"], "mentions_by_chapter": {"C01": ["a", "b"]}},
        "e2": {"raw_mentions": ["Shags"], "mentions_by_chapter": {"C03": ["c"]}},
    })
    e = classify_entities([entity], {"PERSON": persons}, chapter_texts=_SHAGGY_TEXT)[0]
    assert (e["total_mentions"], e["chapters_present"]) == (21, 3)


def test_multi_word_name_spelled_otherwise_in_the_text_keeps_its_extracted_count():
    e = _classify_one(
        "Tin Woodman", [], "Tin Woodman", {"C01": ["a", "b"]}, {"C01": "The Tin-Woodman."}
    )
    assert (e["total_mentions"], e["chapters_present"]) == (2, 1)


def test_without_chapter_text_a_multi_word_name_keeps_its_extracted_count():
    e = _classify_one("Shaggy Man", [], "Shaggy Man", {"C01": ["a", "b"]}, None)
    assert (e["total_mentions"], e["chapters_present"]) == (2, 1)


def test_multi_word_name_is_not_counted_in_frontmatter():
    e = _classify_one("Shaggy Man", [], "Shaggy Man", {"C01": ["a", "b"]},
                      {**_SHAGGY_TEXT, "toc": "The Shaggy Man. " * 5}, frontmatter_ids={"toc"})
    assert (e["total_mentions"], e["chapters_present"]) == (20, 2)


def test_offstage_still_reads_frontmatter():
    entities, registries = _offstage_entities()
    enriched = classify_entities(
        entities, registries, chapter_texts={"C01": _MOCK_TURTLE_CHAPTER}, frontmatter_ids={"C01"}
    )
    assert enriched[0]["offstage"] is True


def test_run_studio_mode_leaves_tagged_sections_out_of_the_count(monkeypatch, classification_tmp_env):
    """chapters.json drops the frontmatter flag: the stage reads it from epub_data.json."""
    import io
    import json
    import yaml
    from scripts.entity_classification import run_studio_mode

    tmp_path, processing_dir = classification_tmp_env
    (processing_dir / "chapters.json").write_text(
        json.dumps({"chapters": {"toc": "The Shaggy Man.", "c01": "The shaggy man sat."}})
    )
    (processing_dir / "epub_data.json").write_text(
        json.dumps({"chapters": [{"id": "toc", "frontmatter": True}, {"id": "c01"}]})
    )
    entities = [{"canonical_name": "Shaggy Man", "type": "PERSON", "aliases": [],
                 "source_ids": [], "relevant": True}]
    payload = {
        "additional_context": yaml.dump({"file_path": str(tmp_path / "books" / "testbook.epub")}),
        "previous_outputs": {
            "alias-resolution": {"entities": entities, "narrator": None},
            "relationship-extraction": {
                "entities": entities, "relationships": [], "stats": {}, "narrator": None,
            },
        },
        "all_stage_outputs": {},
    }
    monkeypatch.setattr(
        "sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()), encoding="utf-8")
    )
    captured = io.StringIO()
    monkeypatch.setattr("sys.stdout", captured)
    run_studio_mode()

    entity = json.loads(captured.getvalue())["entities"][0]
    assert (entity["total_mentions"], entity["chapters_present"]) == (1, 1)
