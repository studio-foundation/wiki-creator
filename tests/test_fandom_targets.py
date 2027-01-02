"""STU-2382: the Fandom targets, over a frozen sample of an invented wiki."""
from pathlib import Path

import pytest
import yaml

from scripts import fandom_targets as script
from wiki_creator.fandom_targets import (
    Entity,
    Page,
    Vocabulary,
    capability_gaps,
    coverage,
    match_names,
    merge_rosters,
    page_tier,
    prose_length,
)
from wiki_creator.page_templates import infobox_tokens, load_lang_template

SAMPLE = Path(__file__).parent / "fixtures" / "fandom_targets"
CONFIG = yaml.safe_load(
    (Path(script.__file__).with_suffix(".yaml")).read_text(encoding="utf-8")
)


@pytest.fixture
def vocabulary():
    return Vocabulary(CONFIG, load_lang_template("en")["labels"])


@pytest.fixture
def fandom(vocabulary):
    return script.load_fandom(
        SAMPLE / "corpus/brinewiki/lora_dataset_fandom.jsonl", vocabulary, ["salt"])


@pytest.fixture
def ours(vocabulary):
    return script.load_ours(
        SAMPLE / "library/ann_author/brine", vocabulary, ["salt"], CONFIG["types"], ["the"])


def _page(title, **kw):
    return Page(**{"title": title, "type": "PERSON", "slots": set(), "sections": set(),
                   "features": set(), "length": 0, "links": set(), "categories": 0, **kw})


def _entity(name, *aliases):
    return Entity(name, "PERSON", "minor", 1, {n.casefold() for n in (name, *aliases)},
                  [name, *aliases])


def test_category_listing_is_counted_and_kept_out_of_the_pages(fandom):
    pages, listings, scraped = fandom
    assert (len(pages), listings, scraped) == (4, 1, "2026-08-02")


def test_wiki_page_folds_onto_our_tokens(fandom):
    mara = fandom[0][0]
    assert mara.slots == {"nom", "hair", "status"}
    assert mara.sections == {"biography", "personality"}
    assert mara.features == {"citations", "quotes", "per_tome"}
    assert mara.links == {"salt guild", "tobin"}
    assert mara.categories == 2


def test_unknown_and_empty_values_fill_nothing(fandom):
    _, tobin, hesk, harbor = fandom[0]
    assert tobin.slots == {"nom"}
    assert harbor.slots == {"type"}
    assert hesk.features == {"image"}


def test_reference_lists_are_not_citations(fandom, ours):
    assert fandom[0][1].features == set()
    assert ours.pages[0].features == set()


def test_coverage_is_a_share_of_every_page_of_the_type(fandom):
    persons = [p for p in fandom[0] if p.type == "PERSON"]
    assert coverage(persons, "slots") == {
        "nom": pytest.approx(2 / 3), "hair": pytest.approx(1 / 3), "status": pytest.approx(1 / 3)}


def test_prose_length_counts_what_a_reader_sees():
    wikitext = ("{{Infobox|a=b}}\n== History ==\n'''Mara''' met [[Tobin|a boy]].<ref>ch. 1</ref>\n"
                "[[File:m.png|thumb|Mara]]\n[[Category:Characters]]")
    assert prose_length(wikitext) == len("Mara met a boy.")


def test_tier_cuts():
    cuts = {"principal": 100, "secondary": 10}
    assert [page_tier(_page("x", length=n), cuts) for n in (100, 99, 10, 9)] == [
        "principal", "secondary", "secondary", "minor"]


def test_our_roster_and_export(ours):
    assert {(e.name, e.type, e.tier) for e in ours.entities} == {
        ("Mara", "PERSON", "principal"), ("TOBIN", "PERSON", "secondary"),
        ("The Wardens", "ORG", "secondary"), ("Pell", "PERSON", "minor"),
        ("Brass Key", "OTHER", "minor")}
    assert [p.title for p in ours.pages] == ["Mara"]
    mara = ours.pages[0]
    assert mara.slots == {"nom", "status", "gender", "friends_allies"}
    assert mara.sections == {"biography", "references"}
    assert (mara.links, mara.categories) == ({"tobin"}, 2)


def test_every_slot_we_export_keeps_its_token(vocabulary):
    for etype, ours in CONFIG["types"].items():
        tokens = {token for name in ours for token in infobox_tokens(name)}
        assert set(vocabulary.slots(etype, dict.fromkeys(tokens, "x"))) == tokens


def test_rosters_merge_over_tomes():
    def raw(name, etype, importance, mentions):
        return {"canonical_name": name, "type": etype, "importance": importance,
                "total_mentions": mentions}
    merged = merge_rosters(
        [[raw("The Warden", "ORG", "principal", 3)], [raw("Warden", "PERSON", "figurant", 9)]],
        CONFIG["types"], ["the"])
    assert [(e.name, e.type, e.tier, e.mentions) for e in merged] == [
        ("Warden", "PERSON", "principal", 12)]


def test_names_match_by_alias_then_by_containment():
    pages = [_page("Mara Voss"), _page("Elder Hesk", aliases=["Hesk"]), _page("Tobin (diver)"),
             _page("Ana Reed-Lund"), _page("Ivo Reed")]
    entities = [_entity("Mara"), _entity("Hesk"), _entity("Tobin"), _entity("Ana Reed"),
                _entity("Reed"), _entity("Pell")]
    overlap = match_names(pages, entities)
    assert (overlap.exact, overlap.partial) == (2, 2)
    assert [p.title for p in overlap.missing] == ["Ivo Reed"]
    assert [e.name for e in overlap.extra] == ["Reed", "Pell"]


def test_gaps_skip_declared_tokens_and_rank_by_coverage():
    wikis = [
        {"PERSON": [_page("a", slots={"skin", "nom"}, sections={"quotes"}), _page("b", slots={"skin"})]},
        {"PERSON": [_page("c", slots={"skin"}), _page("d", sections={"quotes", "see also"})]},
    ]
    declared = {(t, k): set() for t in CONFIG["types"] for k in ("infobox", "section", "feature")}
    declared["PERSON", "infobox"] = {"nom"}
    gaps = capability_gaps(wikis, declared, CONFIG)
    assert [(g.item, g.means, g.wikis) for g in gaps] == [
        ("skin", {"PERSON": 0.75}, 2), ("quotes", {"PERSON": 0.5}, 2),
        ("see also", {"PERSON": 0.25}, 1)]


def test_report_gives_the_target_when_we_have_nothing(tmp_path):
    config = {**CONFIG, "series": [
        {"series": "brine", "wiki": "brinewiki", "title": "Brine", "tomes": ["salt"]},
        {"series": "unwritten", "wiki": "brinewiki", "title": "Unwritten", "tomes": []}]}
    report, counts = script.build_report(
        SAMPLE / "corpus", SAMPLE / "library", config, "2027-01-01")
    brine, unwritten = report.split("## Unwritten")
    assert counts == {"brinewiki": 5}
    assert "| Person | Pages | 3 | 3 | 0 |" in brine
    assert "| Person | Status | 33% | 100% | +67 pts | yes |" in brine
    assert "**Absent from ours, most linked first:** Brine Harbor, Old Hesk." in brine
    assert "| Person | Pages | 3 | absent |  |" in unwritten
    assert "| Person | Status | 33% | absent |  | yes |" in unwritten
    assert str(SAMPLE) not in report and "runs the" not in report
