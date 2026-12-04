"""STU-785: an ORG page lists its members, inverted from the PERSON `affiliation`
verdicts already on disk, in a Members infobox slot and a Members section that the
writer never authors. STU-2193: a FACTION page does the same."""
from pathlib import Path

import scripts.generate_wiki_pages as gwp
from scripts.wiki_preparation import build_entity_bundle, org_members
from wiki_creator.page_templates import resolve_template

VARDEN = {"canonical_name": "Varden", "type": "ORG", "importance": "principal", "aliases": []}
DETERMINERS = ["the"]
ENTITIES = {
    "Eragon": {"canonical_name": "Eragon", "type": "PERSON", "total_mentions": 900},
    "Ajihad": {"canonical_name": "Ajihad", "type": "PERSON", "total_mentions": 40},
    "Brom": {"canonical_name": "Brom", "type": "PERSON", "total_mentions": 300},
    "Farthen Dûr": {"canonical_name": "Farthen Dûr", "type": "PLACE", "total_mentions": 50},
}
VERDICTS = {
    "Ajihad": {"affiliation": "THE VARDEN", "quote": "x"},
    "Eragon": {"affiliation": "Varden", "quote": "x"},
    "Brom": {"affiliation": "Riders", "quote": "x"},
    "Farthen Dûr": {"affiliation": "Varden", "quote": "x"},
    "Orik": {"affiliation": "Varden", "quote": "x"},
}


def test_members_are_the_people_whose_affiliation_names_the_org():
    # Brom names another group, Farthen Dûr is no person, Orik has no page.
    assert org_members(VARDEN, ENTITIES, VERDICTS, DETERMINERS) == ["Eragon", "Ajihad"]


def test_a_faction_lists_its_members_too():
    assert org_members({**VARDEN, "type": "FACTION"}, ENTITIES, VERDICTS, DETERMINERS) == ["Eragon", "Ajihad"]


def test_a_non_group_has_no_members():
    assert org_members({**VARDEN, "type": "PLACE"}, ENTITIES, VERDICTS, DETERMINERS) == []


def test_preparation_stamps_members_onto_the_org_bundle():
    bundle = build_entity_bundle(
        entity=VARDEN, relationships=[], persons={}, places={}, orgs={}, events={},
        entities_by_name=ENTITIES, affiliation_verdicts=VERDICTS, determiners=DETERMINERS,
    )
    assert bundle["members"] == ["Eragon", "Ajihad"]


def test_org_declares_members_and_trivia():
    principal = resolve_template("ORG", "principal", {})
    assert "members" in [s.token for s in principal.infobox()]
    assert {"members", "trivia"} <= set(principal.section_tokens())


def test_faction_declares_members():
    principal = resolve_template("FACTION", "principal", {})
    assert "members" in [s.token for s in principal.infobox()]
    assert "members" in principal.section_tokens()


def test_the_members_slot_overwrites_the_writers_guess_and_clears_when_empty():
    page = {"infobox_fields": {"members": "Les Ombres"}}
    gwp._bind_batch_fields(page, {**VARDEN, "members": ["Eragon", "Ajihad"]}, {})
    assert page["infobox_fields"]["members"] == "[[Eragon]], [[Ajihad]]"

    page = {"infobox_fields": {"members": "Les Ombres"}}
    gwp._bind_batch_fields(page, VARDEN, {})
    assert "members" not in page["infobox_fields"]


def _generate(monkeypatch, entity, content, *, dry_run=False):
    seen = {}

    def fake(**kw):
        seen["sections"] = kw["sections"]
        return {"title": entity["canonical_name"], "infobox_fields": {}, "content": content}

    monkeypatch.setattr(gwp, "_run_generation_for_entity", fake)
    page = gwp._run_generation(
        entity=entity, book_title="Eragon", model="m", timeout=10,
        sections=["infobox", "biography", "members", "references"], max_tokens=800,
        dry_run=dry_run, debug_dir=Path("/tmp"), language="en")
    return page, seen["sections"]


def test_the_writer_never_sees_the_members_section(monkeypatch):
    _, sections = _generate(monkeypatch, {**VARDEN, "members": ["Eragon"]}, "## Biography\n\nx")
    assert "members" not in sections


def test_the_members_section_lands_before_references(monkeypatch):
    page, _ = _generate(
        monkeypatch, {**VARDEN, "members": ["Eragon", "Ajihad"]},
        "## Biography\n\nRebels.\n\n## References\n\n<references/>",
    )
    assert page["content"] == (
        "## Biography\n\nRebels.\n\n"
        "## Members\n\n- [[Eragon]]\n- [[Ajihad]]\n\n"
        "## References\n\n<references/>"
    )


def test_an_org_with_no_members_gets_no_section(monkeypatch):
    page, _ = _generate(monkeypatch, VARDEN, "## Biography\n\nRebels.")
    assert page["content"] == "## Biography\n\nRebels."
