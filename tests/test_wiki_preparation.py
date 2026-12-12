"""Tests for scripts/wiki_preparation.py."""

import io
import json
import sys
from pathlib import Path

import pytest

from scripts.wiki_preparation import (
    build_chapter_summary_context,
    build_entity_bundle,
    chapter_summary_output_from_payload,
    events_for_entity,
    extract_context,
    filter_relationships,
    read_plot_events,
    write_batches,
)
from wiki_creator import studio_io
from wiki_creator.entity_status import DEFAULT_STATUS
from wiki_creator.types import EntityFull


def _write_classified(paths, entities, relationships=()) -> None:
    """Write entities_classified.json the way wiki-resolution's entity-classification
    stage does — main() reads it from disk, not from stage context (STU-455)."""
    (Path(paths.processing) / "entities_classified.json").write_text(
        json.dumps({
            "entities": list(entities),
            "relationships": list(relationships),
            "narrator": None,
        }),
        encoding="utf-8",
    )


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


def _registries():
    persons = {
        "p1": {
            "first_seen": "ch01",
            "mentions_by_chapter": {
                "ch01": ["Dorian parle avec Chaol."],
                "ch02": ["Dorian rencontre Celaena."],
            },
        },
        "p2": {
            "first_seen": "ch01",
            "mentions_by_chapter": {
                "ch01": ["Celaena observe Dorian."],
            },
        },
        "p3": {
            "first_seen": "ch02",
            "mentions_by_chapter": {
                "ch02": ["Chaol protège Dorian."],
            },
        },
        "p4": {
            "first_seen": "ch03",
            "mentions_by_chapter": {
                "ch03": ["Le roi parle a Dorian."],
            },
        },
        "p5": {
            "first_seen": "ch04",
            "mentions_by_chapter": {
                "ch04": ["Nehemia voit Dorian."],
            },
        },
        "p6": {
            "first_seen": "ch05",
            "mentions_by_chapter": {
                "ch05": ["Cain defie Dorian."],
            },
        },
        "p7": {
            "first_seen": "ch06",
            "mentions_by_chapter": {
                "ch06": ["Nox suit Dorian."],
            },
        },
    }
    return {"PERSON": _pf(persons)}


def test_build_entity_bundle_builds_sorted_limited_related_context():
    registries = _registries()
    entities_by_name = {
        "Dorian Havilliard": {
            "canonical_name": "Dorian Havilliard",
            "type": "PERSON",
            "importance": "principal",
            "source_ids": ["p1"],
        },
        "Celaena": {
            "canonical_name": "Celaena",
            "type": "PERSON",
            "importance": "principal",
            "source_ids": ["p2"],
        },
        "Chaol Westfall": {
            "canonical_name": "Chaol Westfall",
            "type": "PERSON",
            "importance": "principal",
            "source_ids": ["p3"],
        },
        "The King": {
            "canonical_name": "The King",
            "type": "PERSON",
            "importance": "principal",
            "source_ids": ["p4"],
        },
        "Nehemia": {
            "canonical_name": "Nehemia",
            "type": "PERSON",
            "importance": "secondary",
            "source_ids": ["p5"],
        },
        "Cain": {
            "canonical_name": "Cain",
            "type": "PERSON",
            "importance": "secondary",
            "source_ids": ["p6"],
        },
        "Nox": {
            "canonical_name": "Nox",
            "type": "PERSON",
            "importance": "figurant",
            "source_ids": ["p7"],
        },
    }
    relationships = [
        {"entity_a": "Dorian Havilliard", "entity_b": "Celaena", "cooccurrence_count": 175},
        {"entity_a": "Chaol Westfall", "entity_b": "Dorian Havilliard", "cooccurrence_count": 116},
        {"entity_a": "Dorian Havilliard", "entity_b": "The King", "cooccurrence_count": 99},
        {"entity_a": "Nehemia", "entity_b": "Dorian Havilliard", "cooccurrence_count": 95},
        {"entity_a": "Dorian Havilliard", "entity_b": "Cain", "cooccurrence_count": 70},
        {"entity_a": "Nox", "entity_b": "Dorian Havilliard", "cooccurrence_count": 40},
        {"entity_a": "Dorian Havilliard", "entity_b": "", "cooccurrence_count": 999},
    ]

    bundle = build_entity_bundle(
        entities_by_name["Dorian Havilliard"],
        relationships,
        registries,
        entities_by_name,
    )

    related = bundle["related_context"]
    assert len(related) == 5
    assert [r["related_name"] for r in related] == [
        "Celaena",
        "Chaol Westfall",
        "The King",
        "Nehemia",
        "Cain",
    ]
    assert related[0]["cooccurrence_count"] == 175
    assert related[0]["related_type"] == "PERSON"
    assert related[0]["related_importance"] == "principal"
    assert len(related[0]["support_snippets"]) <= 2


def test_filter_relationships_matches_aliases():
    """Regression: STU-315 – Chaol (canonical) vs Chaol Westfall (in relationships)."""
    relationships = [
        {"entity_a": "Celaena", "entity_b": "Chaol Westfall", "cooccurrence_count": 119},
        {"entity_a": "Chaol Westfall", "entity_b": "Dorian", "cooccurrence_count": 63},
        {"entity_a": "Celaena", "entity_b": "Dorian", "cooccurrence_count": 175},
    ]
    # canonical_name is "Chaol" but relationships use the alias "Chaol Westfall"
    result = filter_relationships("Chaol", relationships, aliases=["Chaol Westfall", "Captain Westfall"])
    assert len(result) == 2
    # Ensure unrelated relationship is excluded
    names = {(r["entity_a"], r["entity_b"]) for r in result}
    assert ("Celaena", "Dorian") not in names


def test_build_entity_bundle_matches_relationships_via_alias():
    """Regression: STU-315 – entity bundle should include relationships matched by alias."""
    registries = _registries()
    entity = {
        "canonical_name": "Chaol",
        "type": "PERSON",
        "importance": "principal",
        "aliases": ["Chaol Westfall", "Captain Westfall"],
        "source_ids": ["p1"],
    }
    relationships = [
        {"entity_a": "Celaena", "entity_b": "Chaol Westfall", "cooccurrence_count": 119},
    ]
    entities_by_name = {"Chaol": entity, "Celaena": {"canonical_name": "Celaena", "type": "PERSON", "importance": "principal"}}

    bundle = build_entity_bundle(entity, relationships, registries, entities_by_name)
    assert len(bundle["relationships"]) == 1
    assert len(bundle["related_context"]) == 1
    assert bundle["related_context"][0]["related_name"] == "Celaena"


def test_build_entity_bundle_tags_confidence():
    """STU-428: signals sent to the writer carry an explicit/inferred/interpretation tag."""
    registries = _registries()
    entity = {
        "canonical_name": "Chaol",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    relationships = [
        {"entity_a": "Celaena", "entity_b": "Chaol", "cooccurrence_count": 119,
         "relationship_type": "ami", "evidence": "Celaena faisait confiance à Chaol."},
        {"entity_a": "Dorian", "entity_b": "Chaol", "cooccurrence_count": 40},
    ]
    entities_by_name = {
        "Chaol": entity,
        "Celaena": {"canonical_name": "Celaena", "type": "PERSON", "importance": "principal"},
        "Dorian": {"canonical_name": "Dorian", "type": "PERSON", "importance": "principal"},
    }

    bundle = build_entity_bundle(entity, relationships, registries, entities_by_name)
    by_pair = {
        (r.get("entity_a"), r.get("entity_b")): r["confidence"]
        for r in bundle["relationships"]
    }
    assert by_pair[("Celaena", "Chaol")] == "explicit"
    assert by_pair[("Dorian", "Chaol")] == "inferred"


def test_build_entity_bundle_tags_revealed_at_chapter():
    """STU-491: each bundle sub-unit carries a normalized reveal chapter."""
    registries = _registries()
    entity = {
        "canonical_name": "Dorian Havilliard",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    entities_by_name = {"Dorian Havilliard": entity}
    relationships = [
        {"entity_a": "Chaol", "entity_b": "Dorian Havilliard", "chapters": ["ch03", "ch01"]},
    ]
    chapter_summaries = {
        "ch01": {"chapter_id": "ch01", "summary_bullets": ["Dorian meets Chaol."]},
    }
    chapter_numbers = {"ch01": 1, "ch02": 2, "ch03": 3}
    plot_events = [{"chapter": 5, "participants": ["Dorian Havilliard"], "description": "duel"}]

    bundle = build_entity_bundle(
        entity,
        relationships,
        registries,
        entities_by_name,
        chapter_summaries=chapter_summaries,
        chapter_numbers=chapter_numbers,
        plot_events=plot_events,
    )

    assert bundle["relationships"][0]["revealed_at_chapter"] == 1
    assert bundle["chapter_summary_context"][0]["revealed_at_chapter"] == 1
    assert bundle["entity_events"][0]["revealed_at_chapter"] == 5


def test_build_entity_bundle_stamps_other_deceased():
    """STU-664: each relation carries whether the *other* party is deceased, so the
    infobox bucket can mark it with a † without generation re-reading statuses."""
    registries = _registries()
    entity = {"canonical_name": "Celaena", "type": "PERSON", "importance": "principal"}
    entities_by_name = {"Celaena": entity}
    relationships = [
        {"entity_a": "Celaena", "entity_b": "Nehemia", "relationship_type": "friend"},
        {"entity_a": "Chaol", "entity_b": "Celaena", "relationship_type": "romance"},
    ]
    status_verdicts = {"Nehemia": {"status": "deceased"}, "Chaol": {"status": "alive"}}

    bundle = build_entity_bundle(
        entity, relationships, registries, entities_by_name,
        status_verdicts=status_verdicts,
    )
    by_other = {
        (r["entity_b"] if r["entity_a"] == "Celaena" else r["entity_a"]): r["other_deceased"]
        for r in bundle["relationships"]
    }
    assert by_other == {"Nehemia": True, "Chaol": False}


def test_build_entity_bundle_stamps_other_paged():
    """STU-2293: a relation to an entity that gets no page is marked, so the
    generated link lists write it as plain text instead of a dead link."""
    entity = {"canonical_name": "Queen", "type": "PERSON", "importance": "principal"}
    relationships = [
        {"entity_a": "Queen", "entity_b": "Ozma", "relationship_type": "family"},
        {"entity_a": "Evanna", "entity_b": "Queen", "relationship_type": "family"},
    ]

    bundle = build_entity_bundle(
        entity, relationships, _registries(), {"Queen": entity},
        paged_names={"Queen", "Ozma"},
    )
    by_other = {
        (r["entity_b"] if r["entity_a"] == "Queen" else r["entity_a"]): r["other_paged"]
        for r in bundle["relationships"]
    }
    assert by_other == {"Ozma": True, "Evanna": False}


def test_build_entity_bundle_related_context_empty_without_relationships():
    registries = _registries()
    entity = {
        "canonical_name": "Dorian Havilliard",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    entities_by_name = {
        "Dorian Havilliard": entity,
    }

    bundle = build_entity_bundle(
        entity,
        [],
        registries,
        entities_by_name,
    )

    assert bundle["related_context"] == []


def test_extract_context_spreads_budget_across_chapters_by_number():
    # STU-711: itemN keys string-sort (item10 < item2), and the char budget used
    # to break front-to-back — Alice, present in 12 chapters, kept only the
    # lexicographic middle (item10..item15) and lost the whole first half.
    mentions_by_chapter = {
        f"item{n}": ["x" * 600 for _ in range(5)]
        for n in range(4, 16)
    }
    persons = _pf({"p1": {"mentions_by_chapter": mentions_by_chapter}})
    entity = {"canonical_name": "Alice", "type": "PERSON", "source_ids": ["p1"]}
    chapter_numbers = {f"item{n}": n for n in range(4, 16)}

    ctx = extract_context(entity, {"PERSON": persons}, chapter_numbers)

    kept = sorted(int(k.removeprefix("item")) for k in ctx)
    # Every chapter is represented (breadth-first spread), not a mid-book window.
    assert kept == list(range(4, 16))
    # And the budget is genuinely binding — coverage is thin, not five full chapters.
    assert sum(len(v) for v in ctx.values()) <= 15


def test_extract_context_falls_back_across_registries_for_retyped_entity():
    registries = _registries()
    # Source id exists in persons registry, but entity type was retagged to PLACE.
    entity = {
        "canonical_name": "Adarlan",
        "type": "PLACE",
        "source_ids": ["p1"],
    }
    ctx = extract_context(entity, registries)
    assert "ch01" in ctx
    assert ctx["ch01"][0] == "Dorian parle avec Chaol."


def test_write_batches_counts_related_context_chars_for_splitting(tmp_path: Path):
    long_snippet = "x" * 12000
    entities = [
        {
            "canonical_name": "Dorian Havilliard",
            "importance": "principal",
            "type": "PERSON",
            "context_by_chapter": {"ch01": ["court"]},
            "related_context": [{"support_snippets": [long_snippet]}],
        },
        {
            "canonical_name": "Chaol Westfall",
            "importance": "principal",
            "type": "PERSON",
            "context_by_chapter": {"ch01": ["guard"]},
            "related_context": [{"support_snippets": [long_snippet]}],
        },
    ]

    class _Paths:
        wiki_inputs = tmp_path

    batches = write_batches(entities, narrator=None, paths=_Paths())

    assert len(batches) == 2


def test_write_batches_includes_secondary_importance_entities(tmp_path: Path):
    """Regression: STU-316 – entities with importance 'secondary' must appear in batches."""
    entities = [
        {
            "canonical_name": "Nehemia",
            "importance": "secondary",
            "type": "PERSON",
            "context_by_chapter": {"ch01": ["Nehemia speaks."]},
            "related_context": [],
        },
        {
            "canonical_name": "Perrington",
            "importance": "secondary",
            "type": "PERSON",
            "context_by_chapter": {"ch01": ["Perrington orders."]},
            "related_context": [],
        },
    ]

    class _Paths:
        wiki_inputs = tmp_path

    batches = write_batches(entities, narrator=None, paths=_Paths())
    assert len(batches) >= 1
    all_names = [e["canonical_name"] for b in batches for e in json.loads((tmp_path / f"{b['batch_id']}.json").read_text())["entities"]]
    assert "Nehemia" in all_names
    assert "Perrington" in all_names


def test_build_entity_bundle_adds_chapter_summary_context_for_person():
    registries = _registries()
    entity = {
        "canonical_name": "Dorian Havilliard",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    entities_by_name = {"Dorian Havilliard": entity}
    chapter_summaries = {
        "ch01": {
            "chapter_id": "ch01",
            "chapter_title": "Chapter 1",
            "summary_bullets": ["Dorian meets Chaol."],
        },
        "ch02": {
            "chapter_id": "ch02",
            "chapter_title": "Chapter 2",
            "summary_bullets": ["Dorian discusses strategy."],
        },
        "ch03": {
            "chapter_id": "ch03",
            "chapter_title": "Chapter 3",
            "summary_bullets": ["This chapter should be ignored for Dorian."],
        },
    }

    bundle = build_entity_bundle(
        entity,
        [],
        registries,
        entities_by_name,
        chapter_summaries=chapter_summaries,
        chapter_summary_max=8,
    )

    assert [x["chapter_key"] for x in bundle["chapter_summary_context"]] == ["ch01", "ch02"]


def test_build_entity_bundle_adds_chapter_summary_context_when_summaries_are_keyed_by_title():
    registries = _registries()
    entity = {
        "canonical_name": "Dorian Havilliard",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    entities_by_name = {"Dorian Havilliard": entity}
    chapter_summaries = {
        "Chapter 1": {
            "chapter_id": "ch01",
            "chapter_title": "Chapter 1",
            "summary_bullets": ["Dorian meets Chaol."],
        },
        "Chapter 2": {
            "chapter_id": "ch02",
            "chapter_title": "Chapter 2",
            "summary_bullets": ["Dorian discusses strategy."],
        },
    }

    bundle = build_entity_bundle(
        entity,
        [],
        registries,
        entities_by_name,
        chapter_summaries=chapter_summaries,
        chapter_summary_max=8,
    )

    assert [x["chapter_key"] for x in bundle["chapter_summary_context"]] == ["ch01", "ch02"]


def test_build_chapter_summary_context_matches_xhtml_keys_to_chapter_title_keys():
    """context_by_chapter uses 'C{N}.xhtml' keys; chapter_summaries uses 'Chapter N' — must match."""
    registries = _registries()
    entity = {
        "canonical_name": "Celaena",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    chapter_summaries = {
        "Chapter 25": {
            "chapter_id": None,
            "chapter_title": "Chapter 25",
            "summary_bullets": ["Celaena faces the champion trials."],
        },
    }
    context_by_chapter = {"C25.xhtml": ["She drew her blade."]}

    from scripts.wiki_preparation import build_chapter_summary_context
    result = build_chapter_summary_context(
        entity=entity,
        chapter_summaries=chapter_summaries,
        chapter_summary_max=8,
        context_by_chapter=context_by_chapter,
        chapter_numbers={"C25.xhtml": 25},
    )
    assert len(result) == 1
    assert result[0]["chapter_key"] == "C25.xhtml"
    assert result[0]["summary_bullets"] == ["Celaena faces the champion trials."]


def test_build_chapter_summary_context_includes_temporal_context():
    entity = {"type": "PERSON", "canonical_name": "Celaena", "chapter_mentions": {}}
    chapter_summaries = {
        "Chapter 1": {
            "chapter_id": "ch01",
            "chapter_title": "Chapter 1",
            "summary_bullets": ["Celaena arrived at the castle."],
            "temporal_context": "flashback",
        }
    }
    context_by_chapter = {"Chapter 1": ["some mention"]}
    result = build_chapter_summary_context(entity, chapter_summaries, 10, context_by_chapter, {"Chapter 1": 1})
    assert len(result) == 1
    assert result[0]["temporal_context"] == "flashback"


def test_build_chapter_summary_context_defaults_unknown_when_missing():
    entity = {"type": "PERSON", "canonical_name": "Celaena", "chapter_mentions": {}}
    chapter_summaries = {
        "Chapter 1": {
            "chapter_id": "ch01",
            "chapter_title": "Chapter 1",
            "summary_bullets": ["Celaena arrived."],
        }
    }
    context_by_chapter = {"Chapter 1": ["some mention"]}
    result = build_chapter_summary_context(entity, chapter_summaries, 10, context_by_chapter, {"Chapter 1": 1})
    assert result[0]["temporal_context"] == "unknown"


def test_build_entity_bundle_skips_chapter_summary_context_for_non_person():
    registries = _registries()
    entity = {
        "canonical_name": "Adarlan",
        "type": "PLACE",
        "importance": "secondary",
        "source_ids": [],
    }
    entities_by_name = {"Adarlan": entity}
    chapter_summaries = {
        "ch01": {
            "chapter_id": "ch01",
            "chapter_title": "Chapter 1",
            "summary_bullets": ["Dorian enters the city."],
        }
    }

    bundle = build_entity_bundle(
        entity,
        [],
        registries,
        entities_by_name,
        chapter_summaries=chapter_summaries,
        chapter_summary_max=8,
    )

    assert bundle["chapter_summary_context"] == []


def test_build_entity_bundle_limits_chapter_summary_context_size():
    registries = _registries()
    registries["PERSON"]["p1"].mentions_by_chapter = {
        f"ch{i:02d}": [f"Dorian mention {i}."] for i in range(1, 13)
    }
    entity = {
        "canonical_name": "Dorian Havilliard",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    entities_by_name = {"Dorian Havilliard": entity}
    chapter_summaries = {
        f"ch{i:02d}": {
            "chapter_id": f"ch{i:02d}",
            "chapter_title": f"Chapter {i}",
            "summary_bullets": [f"Bullet {i}"],
        }
        for i in range(1, 13)
    }

    bundle = build_entity_bundle(
        entity,
        [],
        registries,
        entities_by_name,
        chapter_summaries=chapter_summaries,
        chapter_summary_max=4,
    )

    assert len(bundle["chapter_summary_context"]) == 4


def test_write_batches_counts_chapter_summary_context_chars_for_splitting(tmp_path: Path):
    long_bullet = "y" * 12000
    entities = [
        {
            "canonical_name": "Dorian Havilliard",
            "importance": "principal",
            "type": "PERSON",
            "context_by_chapter": {"ch01": ["court"]},
            "related_context": [],
            "chapter_summary_context": [{"chapter_key": "ch01", "summary_bullets": [long_bullet]}],
        },
        {
            "canonical_name": "Chaol Westfall",
            "importance": "principal",
            "type": "PERSON",
            "context_by_chapter": {"ch01": ["guard"]},
            "related_context": [],
            "chapter_summary_context": [{"chapter_key": "ch01", "summary_bullets": [long_bullet]}],
        },
    ]

    class _Paths:
        wiki_inputs = tmp_path

    batches = write_batches(entities, narrator=None, paths=_Paths())

    assert len(batches) == 2


def test_chapter_summary_output_from_payload_reads_all_stage_outputs():
    payload = {
        "all_stage_outputs": {
            "chapter-summary": {"chapter_summaries": {"ch01": {"summary_bullets": ["x"]}}},
        }
    }
    assert "ch01" in chapter_summary_output_from_payload(payload)["chapter_summaries"]


def test_chapter_summary_output_from_payload_ignores_a_non_chapter_summary_previous_stage():
    """STU-455: entity-classification is read from disk now, so a previous stage
    carrying its shape must not be mistaken for a chapter-summary output."""
    payload = {"previous_stage_output": {"entities": [{"canonical_name": "Dorian"}]}}
    assert chapter_summary_output_from_payload(payload) == {}


def test_build_chapter_summary_context_uses_chapter_id_to_title_when_heuristic_fails():
    """When EPUB ID doesn't match C{N}.xhtml pattern, chapter_id_to_title map must resolve the summary."""
    entity = {"type": "PERSON", "canonical_name": "Celaena"}
    chapter_summaries = {
        "The Glass Castle": {
            "chapter_id": None,
            "chapter_title": "The Glass Castle",
            "summary_bullets": ["Celaena enters the castle."],
            "temporal_context": "present",
        }
    }
    # EPUB ID is "chapter_01.xhtml" — _epub_key_to_chapter_label returns None for this pattern.
    context_by_chapter = {"chapter_01.xhtml": ["She stepped inside."]}
    chapter_id_to_title = {"chapter_01.xhtml": "The Glass Castle"}

    result = build_chapter_summary_context(
        entity=entity,
        chapter_summaries=chapter_summaries,
        chapter_summary_max=8,
        context_by_chapter=context_by_chapter,
        chapter_numbers={"chapter_01.xhtml": 1},
        chapter_id_to_title=chapter_id_to_title,
    )
    assert len(result) == 1
    assert result[0]["chapter_key"] == "chapter_01.xhtml"
    assert result[0]["summary_bullets"] == ["Celaena enters the castle."]
    assert result[0]["temporal_context"] == "present"


def test_main_injects_chapter_id_to_title_from_epub_data(tmp_path: Path, monkeypatch):
    """main() builds chapter_id_to_title from epub_data.json and passes it for reconciliation."""
    import scripts.wiki_preparation as wp

    processing = tmp_path / "processing"
    wiki_inputs = tmp_path / "wiki_inputs"
    processing.mkdir()
    wiki_inputs.mkdir()

    # epub_data.json with a non-standard EPUB ID
    (processing / "epub_data.json").write_text(
        json.dumps({
            "chapters": [
                {"id": "chapter_01.xhtml", "title": "The Glass Castle", "content": "x" * 500}
            ]
        }),
        encoding="utf-8",
    )

    # chapter_summaries.json keyed by title (what chapter_summary.py writes)
    (processing / "chapter_summaries.json").write_text(
        json.dumps({
            "chapter_summaries": {
                "The Glass Castle": {
                    "chapter_id": "",
                    "chapter_title": "The Glass Castle",
                    "summary_bullets": ["Celaena enters the castle."],
                    "temporal_context": "present",
                }
            }
        }),
        encoding="utf-8",
    )

    for name in ("persons_full", "places_full", "orgs_full", "events_full"):
        (processing / f"{name}.json").write_text(json.dumps({name: {}}), encoding="utf-8")

    class _FakePaths:
        pass
    _FakePaths.processing = processing
    _FakePaths.wiki_inputs = wiki_inputs
    _FakePaths.series_character_graph = processing / "series_character_graph.json"

    monkeypatch.setattr(wp.studio_io, "paths_from_payload", lambda _payload: _FakePaths())
    monkeypatch.setattr(wp, "load_book_config_from_payload", lambda _payload: {})

    entity = {
        "canonical_name": "Celaena",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
        "relevant": True,
        "total_mentions": 1,
        "chapters_present": 1,
        "aliases": [],
    }
    # Inject a persons_full entry so context_by_chapter has the non-standard key
    persons_data = {
        "persons_full": {
            "p1": {
                "type": "PERSON",
                "raw_mentions": ["Celaena"],
                "first_seen": "chapter_01.xhtml",
                "mention_count": 1,
                "mentions_by_chapter": {"chapter_01.xhtml": ["She stepped inside."]},
            }
        }
    }
    (processing / "persons_full.json").write_text(json.dumps(persons_data), encoding="utf-8")
    _write_classified(_FakePaths, [entity])

    payload = {"additional_context": "file_path: fake.epub"}

    stdin_backup = sys.stdin
    stdout_backup = sys.stdout
    captured_out = io.StringIO()
    try:
        sys.stdin = io.StringIO(json.dumps(payload))
        sys.stdout = captured_out
        wp.main()
    finally:
        sys.stdin = stdin_backup
        sys.stdout = stdout_backup

    batch_files = list(wiki_inputs.glob("batch_*.json"))
    assert batch_files, "no batch files written"
    batch = json.loads(batch_files[0].read_text(encoding="utf-8"))
    celaena = next(e for e in batch["entities"] if e["canonical_name"] == "Celaena")
    ctx = celaena.get("chapter_summary_context", [])
    assert len(ctx) == 1, f"expected 1 chapter_summary_context entry, got {ctx}"
    assert ctx[0]["temporal_context"] == "present"


def test_main_reads_faction_mentions_from_factions_full(tmp_path: Path, monkeypatch, capsys):
    """STU-2272: a FACTION whose mentions live only in factions_full.json gets a context."""
    import scripts.wiki_preparation as wp

    class _FakePaths:
        processing = tmp_path / "processing"
        wiki_inputs = tmp_path / "wiki_inputs"
        series_character_graph = processing / "series_character_graph.json"

    _FakePaths.processing.mkdir()
    _FakePaths.wiki_inputs.mkdir()
    (_FakePaths.processing / "factions_full.json").write_text(
        json.dumps({
            "factions_full": {
                "f1": {
                    "type": "FACTION",
                    "raw_mentions": ["Wheelers"],
                    "first_seen": "ch01",
                    "mention_count": 1,
                    "mentions_by_chapter": {"ch01": ["The Wheelers rolled closer."]},
                }
            }
        }),
        encoding="utf-8",
    )
    _write_classified(_FakePaths, [{
        "canonical_name": "Wheelers",
        "type": "FACTION",
        "importance": "principal",
        "source_ids": ["f1"],
        "relevant": True,
        "total_mentions": 1,
        "chapters_present": 1,
        "aliases": [],
    }])
    monkeypatch.setattr(wp.studio_io, "paths_from_payload", lambda _payload: _FakePaths())
    monkeypatch.setattr(wp, "load_book_config_from_payload", lambda _payload: {})
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"additional_context": "file_path: fake.epub"})))

    wp.main()

    batch = json.loads(next(_FakePaths.wiki_inputs.glob("batch_*.json")).read_text(encoding="utf-8"))
    assert batch["entities"][0]["context_by_chapter"] == {"ch01": ["The Wheelers rolled closer."]}
    assert batch["entities"][0]["first_seen"] == "ch01"


def test_main_falls_back_to_disk_when_chapter_summary_stage_output_is_empty(tmp_path: Path, monkeypatch):
    """When chapter-summary stage output is missing, main() reads chapter_summaries.json from disk."""
    import scripts.wiki_preparation as wp

    processing = tmp_path / "processing"
    wiki_inputs = tmp_path / "wiki_inputs"
    processing.mkdir()

    # Write chapter_summaries.json to disk
    (processing / "chapter_summaries.json").write_text(
        json.dumps({
            "chapter_summaries": {
                "ch01": {
                    "chapter_id": "ch01",
                    "chapter_title": "Chapter 1",
                    "summary_bullets": ["Celaena arrives at the castle."],
                    "temporal_context": "present",
                }
            }
        }),
        encoding="utf-8",
    )

    # Write required registry files (empty)
    for name in ("persons_full", "places_full", "orgs_full", "events_full"):
        (processing / f"{name}.json").write_text(json.dumps({name: {}}), encoding="utf-8")

    # Patch paths so main() uses tmp_path
    class _FakePaths:
        pass

    _FakePaths.processing = processing
    _FakePaths.wiki_inputs = wiki_inputs
    _FakePaths.series_character_graph = processing / "series_character_graph.json"
    wiki_inputs.mkdir(exist_ok=True)

    monkeypatch.setattr(wp.studio_io, "paths_from_payload", lambda _payload: _FakePaths())
    monkeypatch.setattr(wp, "load_book_config_from_payload", lambda _payload: {})

    entity = {
        "canonical_name": "Celaena",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": [],
        "relevant": True,
        "total_mentions": 1,
        "chapters_present": 1,
        "aliases": [],
    }
    _write_classified(_FakePaths, [entity])
    # chapter-summary stage output intentionally absent / empty
    payload = {"additional_context": "file_path: fake.epub"}

    stdin_backup = sys.stdin
    stdout_backup = sys.stdout
    captured_out = io.StringIO()
    try:
        sys.stdin = io.StringIO(json.dumps(payload))
        sys.stdout = captured_out
        wp.main()
    finally:
        sys.stdin = stdin_backup
        sys.stdout = stdout_backup

    result = json.loads(captured_out.getvalue())
    assert result["total_entities"] == 1

    # Verify the batch file has chapter_summary_context populated from disk
    batch_files = list(wiki_inputs.glob("batch_*.json"))
    assert batch_files, "no batch files written"
    batch = json.loads(batch_files[0].read_text(encoding="utf-8"))
    celaena = next(e for e in batch["entities"] if e["canonical_name"] == "Celaena")
    # chapter_summary_context would be empty here since Celaena has no mentions_by_chapter,
    # but the key point is that no exception was raised and the fallback ran.
    assert "chapter_summary_context" in celaena


def test_batch_chapter_entry_carries_pov():
    """POV fields propagate from the chapter summary into each batch chapter entry."""
    entity = {"canonical_name": "Chaol", "type": "PERSON"}
    summaries = {
        "c1": {
            "chapter_id": "c1",
            "summary_bullets": ["Chaol did a thing."],
            "temporal_context": "present",
            "pov": "third_limited",
            "pov_confidence": "high",
            "pov_character": "Chaol",
            "pov_character_confidence": "high",
            "pov_character_source": "deterministic",
        }
    }
    out = build_chapter_summary_context(
        entity,
        chapter_summaries=summaries,
        chapter_summary_max=8,
        context_by_chapter={"c1": ["ctx"]},
        chapter_numbers={"c1": 1},
        chapter_id_to_title={},
    )
    assert out and out[0]["pov"] == "third_limited"
    assert out[0]["pov_confidence"] == "high"
    assert out[0]["pov_character"] == "Chaol"
    assert out[0]["pov_character_confidence"] == "high"
    assert out[0]["pov_character_source"] == "deterministic"


def test_build_entity_bundle_extracts_titles_from_aliases():
    registries = _registries()
    entity = {
        "canonical_name": "Chaol",
        "type": "PERSON",
        "importance": "secondary",
        "aliases": ["Chaol Westfall", "Captain Westfall"],
    }
    entities_by_name = {"Chaol": entity}
    role_words = ["captain", "duke", "king", "prince", "assassin"]

    bundle = build_entity_bundle(
        entity, [], registries, entities_by_name,
        role_words=role_words,
    )
    assert bundle["titles"] == ["Captain"]


def test_build_entity_bundle_titles_empty_without_role_words():
    registries = _registries()
    entity = {"canonical_name": "Chaol", "type": "PERSON", "importance": "secondary",
              "aliases": ["Captain Westfall"]}
    bundle = build_entity_bundle(
        entity, [], registries, {"Chaol": entity},
    )
    assert bundle["titles"] == []


def test_build_entity_bundle_stamps_status():
    """STU-488: the entity_status.py verdict must reach the batch entity."""
    registries = _registries()
    entity = {"canonical_name": "Brom", "type": "PERSON", "importance": "principal"}
    bundle = build_entity_bundle(
        entity, [], registries, {"Brom": entity},
        status_verdicts={"Brom": {"status": "deceased"}},
    )
    assert bundle["status"] == "deceased"


def test_build_entity_bundle_defaults_status_without_a_verdict():
    """A book that never ran entity_status.py renders every entity unknown."""
    registries = _registries()
    entity = {"canonical_name": "Brom", "type": "PERSON", "importance": "principal"}
    bundle = build_entity_bundle(
        entity, [], registries, {"Brom": entity},
    )
    assert bundle["status"] == DEFAULT_STATUS


def test_main_binds_identity_from_registry(tmp_path: Path, monkeypatch):
    """STU-443 (pas 4): main() rewrites batch identity from registry.json (the
    single source of truth) rather than the classification canonical_name."""
    import scripts.wiki_preparation as wp
    from wiki_creator.registry import EntityRecord, MergeDecision, Registry, _decision_id, entity_slug

    processing = tmp_path / "processing"
    wiki_inputs = tmp_path / "wiki_inputs"
    processing.mkdir()
    wiki_inputs.mkdir()

    for name in ("persons_full", "places_full", "orgs_full", "events_full"):
        (processing / f"{name}.json").write_text(json.dumps({name: {}}), encoding="utf-8")
    persons_data = {"persons_full": {"p1": {
        "type": "PERSON",
        "raw_mentions": ["Celaena Sardothien"],
        "mentions_by_chapter": {"ch01": ["She stepped inside."]},
        "first_seen": "ch01", "mention_count": 1,
    }}}
    (processing / "persons_full.json").write_text(json.dumps(persons_data), encoding="utf-8")

    # Registry canonical differs from the classification surface ("Celaena").
    d_id = _decision_id("extraction_grouping", ("celaena_sardothien", entity_slug("Celaena")), "t")
    record = EntityRecord(
        entity_id="celaena_sardothien", canonical_name="Celaena Sardothien",
        entity_type="PERSON", aliases=["Celaena", "Celaena Sardothien"], decisions=[d_id],
    )
    Registry(
        entities=[record],
        decisions={d_id: MergeDecision(d_id, "extraction_grouping",
                                       ("celaena_sardothien", entity_slug("Celaena")), "t", "medium")},
    ).save(processing / "registry.json")

    class _FakePaths:
        pass
    _FakePaths.processing = processing
    _FakePaths.wiki_inputs = wiki_inputs
    _FakePaths.series_character_graph = processing / "series_character_graph.json"
    monkeypatch.setattr(wp.studio_io, "paths_from_payload", lambda _payload: _FakePaths())
    monkeypatch.setattr(wp, "load_book_config_from_payload", lambda _payload: {})

    _write_classified(_FakePaths, [{
        "canonical_name": "Celaena", "type": "PERSON", "importance": "principal",
        "source_ids": ["p1"], "relevant": True, "aliases": [],
        "total_mentions": 1, "chapters_present": 1,
    }])
    payload = {"additional_context": "file_path: fake.epub"}

    stdin_backup, stdout_backup = sys.stdin, sys.stdout
    try:
        sys.stdin = io.StringIO(json.dumps(payload))
        sys.stdout = io.StringIO()
        wp.main()
    finally:
        sys.stdin, sys.stdout = stdin_backup, stdout_backup

    batch = json.loads(next(wiki_inputs.glob("batch_*.json")).read_text(encoding="utf-8"))
    entity = batch["entities"][0]
    assert entity["canonical_name"] == "Celaena Sardothien"   # bound from registry
    assert entity["aliases"] == ["Celaena"]                    # excludes canonical


def test_entity_events_filtered_by_canonical_name():
    """STU-478: entity_events channel — events where the canonical name participates or occurs."""
    events = [
        {"event_id": "e_ch12_0", "chapter": 12, "description": "duel",
         "participants": ["Celaena Sardothien", "Cain"], "places": ["Rifthold"]},
        {"event_id": "e_ch01_0", "chapter": 1, "description": "freed",
         "participants": ["Dorian Havilliard"], "places": ["Endovier"]},
    ]
    got = events_for_entity("Celaena Sardothien", events)
    assert [e["event_id"] for e in got] == ["e_ch12_0"]
    got_place = events_for_entity("Rifthold", events)
    assert [e["event_id"] for e in got_place] == ["e_ch12_0"]


def test_read_plot_events_absent_warns_and_skips(tmp_path):
    """STU-447: absent events.json degrades to [] (warn-and-skip), no raise."""
    assert read_plot_events(tmp_path / "events.json") == []


def test_read_plot_events_rejects_schema_drift(tmp_path):
    """STU-447: an unknown key on an events.json event propagates ArtifactSchemaError."""
    path = tmp_path / "events.json"
    path.write_text(json.dumps({
        "events": [
            {"event_id": "e_ch1_0", "chapter": 1, "description": "freed",
             "participants": [], "places": [], "outcome": None, "salience": 0.1,
             "source_bullets": [], "surprise": "unexpected"}
        ]
    }), encoding="utf-8")
    with pytest.raises(studio_io.ArtifactSchemaError):
        read_plot_events(path)


# --- STU-511: collation ---

import scripts.wiki_preparation as wp


def _collation_paths(tmp_path: Path):
    processing = tmp_path / "processing_output"
    wiki_inputs = tmp_path / "wiki_inputs"
    processing.mkdir(parents=True)
    wiki_inputs.mkdir(parents=True)

    class _FakePaths:
        pass

    _FakePaths.processing = processing
    _FakePaths.wiki_inputs = wiki_inputs
    _FakePaths.series_character_graph = processing / "series_character_graph.json"
    return _FakePaths


def test_write_collation_pages_writes_artifact(tmp_path: Path):
    paths = _collation_paths(tmp_path)
    entities = [{"canonical_name": "Cain", "type": "PERSON", "importance": "figurant",
                 "total_mentions": 3, "chapters_present": 1, "aliases": []}]
    wp.write_collation_pages(entities, {}, paths)
    data = json.loads((paths.processing / "collation_pages.json").read_text(encoding="utf-8"))
    assert [p["entity_type"] for p in data["pages"]] == ["COLLATION"]
    assert "## Cain" in data["pages"][0]["content"]


def test_write_collation_pages_removes_a_stale_artifact(tmp_path: Path):
    paths = _collation_paths(tmp_path)
    stale = paths.processing / "collation_pages.json"
    stale.write_text(json.dumps({"pages": [{"title": "Personnages mineurs"}]}), encoding="utf-8")
    assert wp.write_collation_pages([], {}, paths) == []
    assert not stale.exists()


def _run_main_with(monkeypatch, paths, book_cfg, entities, relationships=()):
    for name in ("persons_full", "places_full", "orgs_full", "events_full"):
        (paths.processing / f"{name}.json").write_text(json.dumps({name: {}}), encoding="utf-8")
    _write_classified(paths, entities, relationships)
    monkeypatch.setattr(wp.studio_io, "paths_from_payload", lambda _payload: paths)
    monkeypatch.setattr(wp, "load_book_config_from_payload", lambda _payload: book_cfg)
    payload = {"additional_context": "file_path: fake.epub"}
    stdin_backup, stdout_backup = sys.stdin, sys.stdout
    try:
        sys.stdin = io.StringIO(json.dumps(payload))
        sys.stdout = io.StringIO()
        wp.main()
        return json.loads(sys.stdout.getvalue())
    finally:
        sys.stdin, sys.stdout = stdin_backup, stdout_backup


def _classified(name, importance):
    return {"canonical_name": name, "type": "PERSON", "importance": importance,
            "source_ids": [], "relevant": True, "aliases": [],
            "total_mentions": 3, "chapters_present": 1}


def test_main_keeps_figurants_in_batches_without_collation_config(monkeypatch, tmp_path: Path):
    paths = _collation_paths(tmp_path)
    out = _run_main_with(monkeypatch, paths, {}, [_classified("Cain", "figurant")])
    assert out["total_entities"] == 1
    assert not (paths.processing / "collation_pages.json").exists()


def test_main_collates_figurants_off_the_batches(monkeypatch, tmp_path: Path):
    paths = _collation_paths(tmp_path)
    book_cfg = {"generation": {"collation": {"figurant": {"mode": "collective"}}}}
    out = _run_main_with(
        monkeypatch, paths, book_cfg,
        [_classified("Cain", "figurant"), _classified("Celaena", "principal")],
    )
    assert out["total_entities"] == 1
    batch = json.loads(next(paths.wiki_inputs.glob("batch_*.json")).read_text(encoding="utf-8"))
    assert [e["canonical_name"] for e in batch["entities"]] == ["Celaena"]
    pages = json.loads((paths.processing / "collation_pages.json").read_text(encoding="utf-8"))["pages"]
    assert "## Cain" in pages[0]["content"]


def test_main_promotes_a_salient_figurant_back_to_a_dedicated_page(monkeypatch, tmp_path: Path):
    paths = _collation_paths(tmp_path)
    (paths.processing / "events.json").write_text(json.dumps({"events": [
        {"event_id": "e_ch1_0", "chapter": 1, "description": "duel", "participants": ["Cain"],
         "places": [], "outcome": None, "salience": 0.9, "source_bullets": []}
    ]}), encoding="utf-8")
    book_cfg = {"generation": {"collation": {"figurant": {
        "mode": "collective", "promote_if": {"appears_in_event_salience_above": 0.7}}}}}
    out = _run_main_with(monkeypatch, paths, book_cfg, [_classified("Cain", "figurant")])
    assert out["total_entities"] == 1
    assert not (paths.processing / "collation_pages.json").exists()


def test_collated_entities_still_feed_their_neighbours_related_context(monkeypatch, tmp_path: Path):
    """Losing a dedicated page must not cost the neighbours the related-context
    a collated entity contributes — it stays in entities_by_name."""
    paths = _collation_paths(tmp_path)
    book_cfg = {"generation": {"collation": {"figurant": {"mode": "collective"}}}}
    _run_main_with(
        monkeypatch, paths, book_cfg,
        [_classified("Celaena", "principal"), _classified("Cain", "figurant")],
        relationships=[{"entity_a": "Celaena", "entity_b": "Cain", "cooccurrence_count": 4}],
    )
    batch = json.loads(next(paths.wiki_inputs.glob("batch_*.json")).read_text(encoding="utf-8"))
    related = batch["entities"][0]["related_context"]
    assert [r["related_name"] for r in related] == ["Cain"]
    assert related[0]["related_type"] == "PERSON"   # resolved via entities_by_name


def test_dropped_entities_are_gone_from_related_context(monkeypatch, tmp_path: Path):
    """mode=drop means gone from the wiki — including as a neighbour's context."""
    paths = _collation_paths(tmp_path)
    book_cfg = {"generation": {"collation": {"figurant": {"mode": "drop"}}}}
    _run_main_with(
        monkeypatch, paths, book_cfg,
        [_classified("Celaena", "principal"), _classified("Cain", "figurant")],
        relationships=[{"entity_a": "Celaena", "entity_b": "Cain", "cooccurrence_count": 4}],
    )
    batch = json.loads(next(paths.wiki_inputs.glob("batch_*.json")).read_text(encoding="utf-8"))
    assert batch["entities"][0]["related_context"][0]["related_type"] is None


def test_build_chapter_summary_context_follows_narrative_order_not_id_spelling():
    """STU-550: on a book whose section ids are not zero-padded, sorting the keys as
    strings put `bookcontent10_0` before `bookcontent2_0` — so an entity present
    throughout Narnia was summarized from chapters 9-16 and never from the wardrobe."""
    entity = {"type": "PERSON", "canonical_name": "Lucy"}
    ids = [f"bookcontent{i}_0" for i in range(2, 19)]
    chapter_numbers = {section_id: n for n, section_id in enumerate(ids, start=1)}
    chapter_summaries = {
        section_id: {"chapter_id": section_id, "summary_bullets": [f"Lucy in chapter {n}."]}
        for section_id, n in chapter_numbers.items()
    }
    context_by_chapter = {section_id: ["Lucy was there."] for section_id in ids}

    result = build_chapter_summary_context(
        entity=entity,
        chapter_summaries=chapter_summaries,
        chapter_summary_max=8,
        context_by_chapter=context_by_chapter,
        chapter_numbers=chapter_numbers,
    )

    assert [r["revealed_at_chapter"] for r in result] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert result[0]["chapter_key"] == "bookcontent2_0"


def test_build_entity_bundle_hands_chapter_numbers_out_not_section_ids():
    """STU-550: the bundle is the boundary — `x101.xhtml` is chapter 1, not 101."""
    registries = _registries()
    entity = {
        "canonical_name": "Dorian Havilliard",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    entities_by_name = {"Dorian Havilliard": entity}
    relationships = [
        {"entity_a": "Chaol", "entity_b": "Dorian Havilliard", "chapters": ["x102.xhtml", "x101.xhtml"]},
    ]

    bundle = build_entity_bundle(
        entity, relationships, registries, entities_by_name,
        chapter_numbers={"x101.xhtml": 1, "x102.xhtml": 2, "ch01": 1, "ch02": 2},
    )

    assert bundle["relationships"][0]["chapters"] == [2, 1]
    assert bundle["relationships"][0]["revealed_at_chapter"] == 1
    assert bundle["context_chapters"] == [1, 2]


def test_build_entity_bundle_maps_context_ids_to_chapter_positions():
    """STU-580: the bundle carries a section id -> position map for the entity's
    own context, so the label generator never counts digits out of the id.
    `bookcontent2_0` is the first narrative chapter (front matter precedes it),
    hence position 1 — not 2."""
    persons = _pf({
        "p1": {
            "first_seen": "bookcontent2_0",
            "mentions_by_chapter": {
                "bookcontent2_0": ["Lucy stepped through the wardrobe."],
                "bookcontent3_0": ["Lucy met the faun."],
            },
        },
    })
    entity = {
        "canonical_name": "Lucy Pevensie",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }

    bundle = build_entity_bundle(
        entity, [], {"PERSON": persons}, {"Lucy Pevensie": entity},
        chapter_numbers={"bookcontent2_0": 1, "bookcontent3_0": 2},
    )

    assert bundle["context_chapter_numbers"] == {"bookcontent2_0": 1, "bookcontent3_0": 2}
    assert bundle["context_chapters"] == [1, 2]


def test_build_entity_bundle_drops_a_chapter_reference_it_cannot_resolve(capsys):
    """STU-550: an unresolvable reference warns; it is never numbered by its digits."""
    registries = _registries()
    entity = {
        "canonical_name": "Dorian Havilliard",
        "type": "PERSON",
        "importance": "principal",
        "source_ids": ["p1"],
    }
    relationships = [
        {"entity_a": "Chaol", "entity_b": "Dorian Havilliard", "chapters": ["x999.xhtml"]},
    ]

    bundle = build_entity_bundle(
        entity, relationships, registries,
        {"Dorian Havilliard": entity}, chapter_numbers={"ch01": 1, "ch02": 2},
    )

    assert bundle["relationships"][0]["chapters"] == []
    assert bundle["relationships"][0]["revealed_at_chapter"] is None
    assert "x999.xhtml" in capsys.readouterr().err
