"""STU-2192: an ORG infobox states its headquarters, founder and status, each
grounded in a sentence of the book."""
import io
import json

import pytest
import yaml

import scripts.generate_wiki_pages as gwp
from scripts.org_facts import resolve_verdicts
from scripts.wiki_preparation import build_entity_bundle, load_org_facts
from wiki_creator.export_helpers import facet_category_tags
from wiki_creator.lang import load_lang_config
from wiki_creator.org_facts import CUE_KEYS, ORG_FACTS, cue_words, org_status_label, parse_org_verdict
from wiki_creator.page_templates import infobox_tokens, slot_label
from wiki_creator.registry import EntityRecord, Mention, Registry
from wiki_creator.series import SeriesCharacter, TomeContribution
from wiki_creator.series_pages import _infobox_fields

SEAT = "The Salt Guild had its seat in Marrow Hall, above the harbour."
FOUNDED = "It was Edda Venn who founded the Salt Guild, forty years before."
DISBANDED = "By spring the Salt Guild was disbanded and its ledgers burned."
STANDS = "The Salt Guild still weighed every sack on the quay."
CO_MENTION = "The Salt Guild sent Corin Ash to Marrow Hall."
ELSEWHERE = "The Lantern Order kept its headquarters in Veil Tower."
BOOK_TEXT = "\n".join([SEAT, FOUNDED, DISBANDED, STANDS, CO_MENTION, ELSEWHERE])
ROSTER = {
    "PERSON": {"edda venn": "Edda Venn", "corin ash": "Corin Ash"},
    "PLACE": {"marrow hall": "Marrow Hall", "the hall": "Marrow Hall", "veil tower": "Veil Tower"},
}
CUES = cue_words(load_lang_config("en"))

REPLY = {
    "headquarters": {"value": "Marrow Hall", "quote": SEAT},
    "founder": [{"value": "Edda Venn", "quote": FOUNDED}],
    "status": {"value": "defunct", "quote": DISBANDED},
}


def _parse(book_text=BOOK_TEXT, **claims):
    empty = {"headquarters": {}, "founder": [], "status": {}}
    return parse_org_verdict({**empty, **claims}, "Salt Guild", [], book_text, ROSTER, CUES)


# --- parse_org_verdict --------------------------------------------------------


def test_a_grounded_reply_survives_whole_with_its_quotes():
    assert _parse(**REPLY) == REPLY


def test_an_alias_resolves_to_the_canonical_name():
    text = "The Salt Guild was run from the Hall."
    facts = _parse(book_text=text, headquarters={"value": "the Hall", "quote": text})
    assert facts["headquarters"]["value"] == "Marrow Hall"


def test_a_quote_the_book_does_not_contain_is_rejected():
    invented = "The Salt Guild was based in Marrow Hall and disbanded; Edda Venn founded it."
    assert _parse(
        headquarters={"value": "Marrow Hall", "quote": invented},
        founder=[{"value": "Edda Venn", "quote": invented}],
        status={"value": "defunct", "quote": invented},
    ) == {}


def test_a_claim_with_no_quote_is_rejected():
    assert _parse(
        headquarters={"value": "Marrow Hall", "quote": ""},
        founder=[{"value": "Edda Venn"}],
        status={"value": "active", "quote": ""},
    ) == {}


def test_a_quote_about_another_organization_is_rejected():
    assert _parse(headquarters={"value": "Veil Tower", "quote": ELSEWHERE}) == {}


def test_naming_both_ends_is_not_stating_the_fact():
    assert _parse(
        headquarters={"value": "Marrow Hall", "quote": CO_MENTION},
        founder=[{"value": "Corin Ash", "quote": CO_MENTION}],
        status={"value": "defunct", "quote": CO_MENTION},
    ) == {}


def test_headquarters_is_a_place_and_a_founder_a_person():
    assert _parse(
        headquarters={"value": "Edda Venn", "quote": FOUNDED},
        founder=[{"value": "Marrow Hall", "quote": SEAT}],
    ) == {}


def test_an_organization_is_not_its_own_headquarters():
    roster = {"PERSON": {}, "PLACE": {"salt guild": "Salt Guild"}}
    claim = {"headquarters": {"value": "Salt Guild", "quote": SEAT}}
    assert parse_org_verdict(claim, "Salt Guild", [], BOOK_TEXT, roster, CUES) == {}


def test_active_needs_no_cue_word_and_an_unknown_status_is_dropped():
    assert _parse(status={"value": "Active", "quote": STANDS})["status"]["value"] == "active"
    assert _parse(status={"value": "thriving", "quote": STANDS}) == {}


def test_one_ungrounded_fact_does_not_cost_the_others():
    facts = _parse(**{**REPLY, "headquarters": {"value": "Veil Tower", "quote": "invented"}})
    assert set(facts) == {"founder", "status"}


def test_a_founder_named_twice_is_listed_once():
    assert len(_parse(founder=REPLY["founder"] * 2)["founder"]) == 1


@pytest.mark.parametrize("payload", [
    "not json", None, 42, {}, {"headquarters": "Marrow Hall", "founder": "Edda Venn", "status": None},
    {"headquarters": [], "founder": ["Edda Venn"], "status": "active"},
])
def test_a_malformed_reply_states_nothing(payload):
    assert parse_org_verdict(payload, "Salt Guild", [], BOOK_TEXT, ROSTER, CUES) == {}


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_both_packs_hold_the_cue_words(lang):
    assert all(cue_words(load_lang_config(lang))[fact] for fact in CUE_KEYS)


# --- resolve_verdicts ---------------------------------------------------------

ROWS = [{"name": "Salt Guild", "aliases": []}, {"name": "Lantern Order", "aliases": []}]


@pytest.mark.parametrize("map_output", [
    None, {"results": None}, {"results": [{"index": 0, "status": "failed"}]},
])
def test_no_usable_result_states_nothing(map_output):
    assert resolve_verdicts(ROWS, map_output, BOOK_TEXT, ROSTER, CUES) == {}


def test_results_fold_by_index():
    map_output = {"results": [
        {"index": 1, "status": "success", "output": {
            "headquarters": {"value": "Veil Tower", "quote": ELSEWHERE}}},
        {"index": 0, "status": "success", "output": json.dumps(REPLY)},
    ]}
    verdicts = resolve_verdicts(ROWS, map_output, BOOK_TEXT, ROSTER, CUES)
    assert verdicts["Salt Guild"] == REPLY
    assert verdicts["Lantern Order"]["headquarters"]["value"] == "Veil Tower"


# --- preparation and rendering ------------------------------------------------

ENTITIES = {
    "Edda Venn": {"canonical_name": "Edda Venn", "type": "PERSON"},
    "Marrow Hall": {"canonical_name": "Marrow Hall", "type": "PLACE"},
}


def _bundle(verdict, etype="ORG"):
    return build_entity_bundle(
        entity={"canonical_name": "Salt Guild", "type": etype, "importance": "principal"},
        relationships=[], persons={}, places={}, orgs={}, events={},
        entities_by_name=ENTITIES, org_facts={"Salt Guild": verdict},
    )


def _bound(entity, fields=None, lang="en"):
    page = {"infobox_fields": dict(fields or {})}
    gwp._bind_batch_fields(page, entity, {"language": lang})
    return page["infobox_fields"]


def test_the_infobox_renders_the_three_facts():
    fields = _bound(_bundle(REPLY), {"headquarters": "a guess", "status": "a guess"})
    assert fields["headquarters"] == "[[Marrow Hall]]"
    assert fields["founder"] == "[[Edda Venn]]"
    assert fields["status"] == "Defunct"


def test_the_status_row_follows_the_output_language():
    assert _bound(_bundle(REPLY), lang="fr")["status"] == "Disparue"


def test_a_name_with_no_page_is_dropped():
    fields = _bound(_bundle({
        "headquarters": {"value": "Veil Tower", "quote": "x"},
        "founder": [{"value": "Nobody", "quote": "x"}],
    }))
    assert not {"headquarters", "founder"} & set(fields)


def test_an_undecided_organization_clears_the_writers_guess():
    fields = _bound(_bundle(None), dict.fromkeys(ORG_FACTS, "a guess"))
    assert not set(ORG_FACTS) & set(fields)


def test_a_characters_status_is_unchanged():
    entity = {**_bundle(None, etype="PERSON"), "status": "deceased"}
    assert _bound(entity)["status"] == "Deceased"


def test_org_declares_the_slots_and_both_packs_label_them():
    assert set(ORG_FACTS) <= set(infobox_tokens("ORG"))
    assert [slot_label(t, "fr") for t in ORG_FACTS] == ["Siège", "Fondateur", "Statut"]


@pytest.mark.parametrize("lang", ["en", "fr"])
@pytest.mark.parametrize("status", ["active", "defunct"])
def test_an_organizations_status_files_it_under_no_character_category(lang, status):
    labels = {f"persons_{s}": s for s in ("alive", "deceased", "missing", "undead")}
    assert facet_category_tags({"status": org_status_label(status, lang)}, labels, lang=lang) == []


def test_the_series_page_keeps_the_latest_tomes_facts():
    def tome(n, fields):
        return TomeContribution(book_id=f"0{n}-b", tome_number=n, title="t",
                                page={"infobox_fields": fields}, status=None, events=[])

    def fields(entity_type):
        return _infobox_fields(SeriesCharacter(
            entity_id="x", canonical_name="X", entity_type=entity_type,
            contributions=[tome(1, {"headquarters": "[[A]]", "status": "Active"}),
                           tome(2, {"headquarters": "[[B]]"})],
        ), "en")

    org = fields("ORG")
    assert org["headquarters"] == "[[B]]"
    assert "Active" in org["status"]
    # A character's page-level status is never read back: only its verdict is.
    assert "status" not in fields("PERSON")


def test_an_absent_artifact_states_nothing(tmp_path):
    assert load_org_facts(tmp_path) == {}


# --- the two stages, end to end on disk ---------------------------------------


def _run(monkeypatch, module, epub, **stage_outputs):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({
        "additional_context": yaml.safe_dump({"title": "T", "language": "en", "file_path": str(epub)}),
        "all_stage_outputs": stage_outputs,
    })))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    module.main()
    return json.loads(out.getvalue())


@pytest.fixture
def book(tmp_path):
    epub = tmp_path / "author" / "series" / "books" / "01-a-book.epub"
    epub.parent.mkdir(parents=True)
    epub.write_bytes(b"only the path is used")
    processing = tmp_path / "author" / "series" / "processing_output" / "01-a-book"
    processing.mkdir(parents=True)
    return epub, processing


def _record(name, etype, context="seen"):
    mentions = [Mention(surface=name, chapter_id="c1", context=context)] if context else []
    return EntityRecord(entity_id=name.lower(), canonical_name=name, entity_type=etype,
                        aliases=[name], mentions=mentions)


def test_pre_skips_and_drops_a_stale_artifact_with_no_registry(book, monkeypatch):
    import scripts.org_facts_pre as pre

    epub, processing = book
    stale = processing / "org_facts.json"
    stale.write_text("{}", encoding="utf-8")
    assert _run(monkeypatch, pre, epub)["needs_verdict"] is False
    assert not stale.exists()


def test_pre_emits_one_item_per_organization_and_post_reads_the_same_index(book, monkeypatch):
    import scripts.org_facts as post
    import scripts.org_facts_pre as pre

    epub, processing = book
    registry = Registry(entities=[
        _record("Marrow Hall", "PLACE"), _record("Nowhere", "ORG", context=None), _record("Salt Guild", "ORG"),
    ])
    (processing / "registry.json").write_text(json.dumps(registry.to_dict()), encoding="utf-8")
    (processing / "chapters.json").write_text(json.dumps({"chapters": {"c1": SEAT}}), encoding="utf-8")

    result = _run(monkeypatch, pre, epub)
    assert result["needs_verdict"] is True
    assert result["entities"] == [
        {"name": "Salt Guild", "aliases": ["Salt Guild"], "passages": [{"chapter": "c1", "text": SEAT}]}
    ]

    claim = {"headquarters": {"value": "Marrow Hall", "quote": SEAT}}
    summary = _run(monkeypatch, post, epub, **{"org-facts-verdict": {"results": [
        {"index": 0, "status": "success", "output": claim},
    ]}})
    assert summary == {"decided": 1, "roster": 1}
    assert load_org_facts(processing) == {"Salt Guild": claim}
