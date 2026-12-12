"""STU-784: a PLACE infobox states its type, country, ruler and residents, each
grounded in a sentence of the book."""
import io
import json

import pytest
import yaml

import scripts.generate_wiki_pages as gwp
from scripts.place_facts import resolve_verdicts
from scripts.wiki_preparation import build_entity_bundle, load_place_facts
from wiki_creator.lang import load_lang_config
from wiki_creator.page_templates import infobox_tokens, slot_label
from wiki_creator.place_facts import PLACE_FACTS, parse_place_verdict
from wiki_creator.registry import EntityRecord, Mention, Registry
from wiki_creator.series import SeriesCharacter, TomeContribution
from wiki_creator.series_pages import _infobox_fields

IN_ALAGAESIA = "The city of Teirm lies on the coast of Surda."
RULED = "Risthart governed Teirm with a hard hand."
LIVES = "Jeod kept a house in Teirm for twenty years."
ELSEWHERE = "Roran lived in Carvahall."
BOOK_TEXT = "\n".join([IN_ALAGAESIA, RULED, LIVES, ELSEWHERE])
ROSTER = {
    "PERSON": {"risthart": "Lord Risthart", "jeod": "Jeod", "roran": "Roran"},
    "PLACE": {"teirm": "Teirm", "carvahall": "Carvahall", "surda": "Surda"},
}
RULER_WORDS = ["governed", "king"]
LANG = {"ruler_words": RULER_WORDS}

REPLY = {
    "type": {"value": "city", "quote": IN_ALAGAESIA},
    "country": {"value": "Surda", "quote": IN_ALAGAESIA},
    "ruler": [{"value": "Risthart", "quote": RULED}],
    "residents": [{"value": "Jeod", "quote": LIVES}],
}


def _parse(**claims):
    empty = {"type": {}, "country": {}, "ruler": [], "residents": []}
    return parse_place_verdict({**empty, **claims}, "Teirm", [], BOOK_TEXT, ROSTER, LANG)


# --- parse_place_verdict ------------------------------------------------------


def test_a_grounded_reply_survives_whole():
    facts = _parse(**REPLY)
    assert facts["type"]["value"] == "city"
    assert facts["country"]["value"] == "Surda"
    # The surface the book used resolves to the canonical name the page carries.
    assert [c["value"] for c in facts["ruler"]] == ["Lord Risthart"]
    assert [c["value"] for c in facts["residents"]] == ["Jeod"]


def test_a_quote_the_book_does_not_contain_is_rejected():
    assert _parse(country={"value": "Surda", "quote": "Teirm is a city of Surda."}) == {}


def test_a_quote_about_another_place_is_rejected():
    assert _parse(residents=[{"value": "Roran", "quote": ELSEWHERE}]) == {}


def test_a_value_the_quote_does_not_name_is_rejected():
    assert _parse(country={"value": "Empire", "quote": IN_ALAGAESIA}) == {}
    assert _parse(ruler=[{"value": "Jeod", "quote": RULED}]) == {}


def test_a_person_off_the_roster_is_rejected():
    roster = {**ROSTER, "PERSON": {}}
    facts = parse_place_verdict(REPLY, "Teirm", [], BOOK_TEXT, roster, LANG)
    assert set(facts) == {"type", "country"}


def test_a_place_is_not_its_own_country():
    text = "The kingdom of Surda held."
    reply = {"country": {"value": "Surda", "quote": text}}
    assert parse_place_verdict(reply, "Surda", [], text, ROSTER, LANG) == {}


OZ_LIVES = "Oz himself is the Great Wizard. He lives in the City of Emeralds."
ASK_GLINDA = "The best thing is to travel to the Land of the South and ask Glinda to help her."
SCARECROW_RULES = "The Scarecrow was now the ruler of the Emerald City."


@pytest.mark.parametrize("place, claims", [
    ("City of Emeralds", {"country": {"value": "Oz", "quote": OZ_LIVES}}),
    ("Land of the South", {"ruler": [{"value": "Glinda", "quote": ASK_GLINDA}]}),
])
def test_a_quote_that_only_mentions_the_value_is_rejected(place, claims):
    roster = {"PERSON": {"oz": "Wizard", "glinda": "Glinda"}, "PLACE": {"land of oz": "Land of Oz"}}
    assert parse_place_verdict(claims, place, [], f"{OZ_LIVES} {ASK_GLINDA}", roster, load_lang_config("en")) == {}


def test_a_ruler_the_quote_says_rules_is_kept():
    roster = {"PERSON": {"scarecrow": "Scarecrow"}, "PLACE": {}}
    claims = {"ruler": [{"value": "Scarecrow", "quote": SCARECROW_RULES}]}
    facts = parse_place_verdict(claims, "Emerald City", [], SCARECROW_RULES, roster, load_lang_config("en"))
    assert [c["value"] for c in facts["ruler"]] == ["Scarecrow"]


def _french_facts(person, quote):
    roster = {"PERSON": {person.casefold(): person}, "PLACE": {}}
    claims = {"ruler": [{"value": person, "quote": quote}]}
    return parse_place_verdict(claims, "Teirm", [], quote, roster, load_lang_config("fr"))


@pytest.mark.parametrize("person, quote", [
    ("Galbatorix", "Galbatorix régna sur Teirm."),
    ("Galbatorix", "Galbatorix dirigeait Teirm."),
    ("Orrin", "Le roi Orrin de Teirm se leva."),
    ("Orrin", "Le roi Orrin régnait à Teirm."),
    ("Orrin", "Orrin était le roi de Teirm."),
    ("Orrin", "Teirm, où régnait Orrin."),
    ("Galbatorix", "Galbatorix dirigeait Teirm et se dirigeait vers Surda."),
])
def test_a_french_ruler_is_kept(person, quote):
    assert "ruler" in _french_facts(person, quote)


@pytest.mark.parametrize("quote", [
    "Eragon se dirigeait vers Teirm.",
    "Eragon vit Teirm et s’y dirigea.",
])
def test_heading_toward_a_place_is_not_ruling_it(quote):
    assert _french_facts("Eragon", quote) == {}


@pytest.mark.parametrize("person, quote", [
    ("Orrin", "Le roi Orrin se dirigea vers Teirm."),
    ("Roi Orrin", "Le roi Orrin quitta Teirm."),
    ("Orrin", "Le roi Orrin de Surda quitta Teirm."),
])
def test_a_french_title_alone_states_no_rule(person, quote):
    assert _french_facts(person, quote) == {}


def _english_ruler(place, person, quote, **aliases):
    roster = {"PERSON": {person.casefold(): person, **aliases}, "PLACE": {}}
    claims = {"ruler": [{"value": person, "quote": quote}]}
    lang = load_lang_config("en")
    return "ruler" in parse_place_verdict(claims, place, [], quote, roster, lang)


@pytest.mark.parametrize("place, person, quote", [
    ("Spine", "Galbatorix",
     "The Spine was one of the only places that King Galbatorix could not call his own."),
    ("Narnia", "Edmund",
     "I would not turn back for the richest jewel in all Narnia. And so say I, said King Edmund."),
    ("Emerald City", "Princess Ozma", "Dorothy met Princess Ozma in the Emerald City."),
    ("Emerald City", "Ozma", "Dorothy left Princess Ozma of Oz in the Emerald City."),
])
def test_a_title_alone_states_no_rule(place, person, quote):
    assert not _english_ruler(place, person, quote)


def test_a_longer_surface_carrying_the_title_is_still_titled():
    quote = "Dorothy met Princess Ozma in the Emerald City."
    assert not _english_ruler("Emerald City", "Ozma", quote, **{"princess ozma": "Ozma"})


@pytest.mark.parametrize("place, person, quote", [
    ("Emerald City", "Princess Ozma",
     "The Emerald City is ruled by a friend of mine, the Princess Ozma"),
    ("Dunkiton", "Kik-a-bray", "They bowed to King Kik-a-bray of Dunkiton."),
    ("Dunkiton", "King Kik-a-bray", "They bowed to King Kik-a-bray of Dunkiton."),
    ("Dunkiton", "King Kik-a-bray of Dunkiton", "They bowed to King Kik-a-bray of Dunkiton."),
    ("Emerald City", "Ozma", "They bowed to Queen Ozma of the Emerald City."),
    ("Narnia", "Peter",
     "Madam, said King Peter, never since we four were Kings and Queens in Narnia"),
    ("Surda", "King", "The King rode back to Surda."),
])
def test_a_title_with_a_statement_of_rule_is_kept(place, person, quote):
    assert _english_ruler(place, person, quote)


@pytest.mark.parametrize("lang, quote", [
    ("en", "Eragon met King Orrin in Surda."),
    ("en", "Eragon met King Orrin of Surda."),
    ("fr", "Eragon rencontra le roi Orrin au Surda."),
    ("fr", "Eragon rencontra le roi Orrin du Surda."),
])
def test_another_persons_title_states_no_rule(lang, quote):
    assert _ruler_beside("Surda", "Eragon", quote, ["Orrin"], lang) == {}


@pytest.mark.parametrize("lang, place, person, quote, others", [
    ("en", "Narnia", "Peter",
     "Madam, said King Peter, never since we four were Kings and Queens in Narnia",
     ["Edmund", "Susan", "Lucy"]),
    ("en", "Surda", "Orrin", "Eragon met King Orrin of Surda.", ["Eragon"]),
    ("en", "Surda", "Eragon", "Eragon ruled Surda after King Orrin.", ["Orrin"]),
    ("en", "Surda", "King", "The King met Queen Nasuada in Surda.", ["Nasuada"]),
    ("en", "Surda", "Eragon", "Eragon fled the king across Surda.", ["Orrin"]),
    # The longest name owns the title.
    ("en", "Surda", "Orrin Vale", "They bowed to King Orrin Vale of Surda.", ["Orrin"]),
    ("fr", "Surda", "Orrin", "Eragon rencontra le roi Orrin du Surda.", ["Eragon"]),
    ("fr", "Surda", "Eragon", "Eragon gouverna le Surda après le roi Orrin.", ["Orrin"]),
])
def test_a_ruler_is_kept_beside_another_person(lang, place, person, quote, others):
    assert _ruler_beside(place, person, quote, others, lang)


def _ruler_beside(place, person, quote, others, lang):
    roster = {"PERSON": {n.casefold(): n for n in (person, *others)}, "PLACE": {}}
    claims = {"ruler": [{"value": person, "quote": quote}]}
    return parse_place_verdict(claims, place, [], quote, roster, load_lang_config(lang))


GOVERNED = "These two Kings and two Queens governed Narnia well"
LONG_LIVE = ("Long Live King Peter! Long Live Queen Susan! "
             "Long Live King Edmund! Long Live Queen Lucy!")
SPINE = "The Spine was one of the only places that King Galbatorix could not call his own"
NAMES_KING = "They bowed to King Galbatorix."


def _two_quotes(place, person, quote, person_quote, text=None, names=(), lang="en"):
    roster = {"PERSON": {n.casefold(): n for n in (person, *names)}, "PLACE": {}}
    claims = {"ruler": [{"value": person, "quote": quote, "person_quote": person_quote}]}
    text = f"{quote}\n{person_quote}" if text is None else text
    return parse_place_verdict(claims, place, [], text, roster, load_lang_config(lang))


@pytest.mark.parametrize("person", ["Edmund", "Susan", "Lucy", "Queen Lucy"])
def test_a_ruler_is_kept_on_a_quote_for_the_place_and_one_for_the_person(person):
    facts = _two_quotes("Narnia", person, GOVERNED, LONG_LIVE)
    assert facts["ruler"] == [{"value": person, "quote": GOVERNED, "person_quote": LONG_LIVE}]


def test_another_persons_bare_title_alias_is_not_a_name():
    quote = "Once a king or queen in Narnia, always a king or queen"
    assert _two_quotes("Narnia", "Lucy", quote, LONG_LIVE, names=["Queen"])


def test_two_quotes_the_model_swapped_still_prove_the_ruler():
    facts = _two_quotes("Narnia", "Lucy", LONG_LIVE, GOVERNED)
    assert facts["ruler"] == [{"value": "Lucy", "quote": GOVERNED, "person_quote": LONG_LIVE}]


def test_a_french_ruler_is_kept_on_two_quotes():
    assert _two_quotes("Teirm", "Orrin", "Deux rois gouvernaient Teirm.", "Le roi Orrin salua.", lang="fr")


@pytest.mark.parametrize("place, person, quote, person_quote", [
    ("Spine", "Galbatorix", SPINE, NAMES_KING),
    # The place quote must name the place, and the other one title the person.
    ("Surda", "Edmund", GOVERNED, LONG_LIVE),
    ("Narnia", "Peter", GOVERNED, "Peter drew his sword."),
    ("Narnia", "Galbatorix", GOVERNED, LONG_LIVE),
    ("Narnia", "Lucy", GOVERNED, ""),
])
def test_two_quotes_that_do_not_prove_the_ruler_are_rejected(place, person, quote, person_quote):
    assert _two_quotes(place, person, quote, person_quote) == {}


@pytest.mark.parametrize("quote", [
    "The Spine was no home to King Orrin", "Men bowed to King Orrin of the Spine",
    "Orrin ruled the Spine",
])
def test_a_place_another_person_rules_proves_nothing(quote):
    assert _two_quotes("Spine", "Galbatorix", quote, NAMES_KING, names=["Orrin"]) == {}


def test_a_quotation_mark_the_model_added_or_dropped_does_not_lose_the_claim():
    book = f"{GOVERNED}\n“Sister,” said Queen Lucy."
    assert _two_quotes("Narnia", "Lucy", f"“{GOVERNED}", "Sister, said Queen Lucy.", text=book)


@pytest.mark.parametrize("text", [GOVERNED, LONG_LIVE])
def test_both_quotes_must_be_in_the_book(text):
    assert _two_quotes("Narnia", "Lucy", GOVERNED, LONG_LIVE, text=text) == {}


def test_one_ungrounded_fact_does_not_cost_the_others():
    facts = _parse(**{**REPLY, "country": {"value": "Empire", "quote": "invented"}})
    assert set(facts) == {"type", "ruler", "residents"}


def test_a_resident_named_twice_is_listed_once():
    facts = _parse(residents=[{"value": "Jeod", "quote": LIVES}] * 2)
    assert len(facts["residents"]) == 1


@pytest.mark.parametrize("payload", [
    "not json", None, 42, {}, {"type": "city", "country": None, "ruler": "Risthart", "residents": ["Jeod"]},
])
def test_a_malformed_reply_states_nothing(payload):
    assert parse_place_verdict(payload, "Teirm", [], BOOK_TEXT, ROSTER, LANG) == {}


# --- resolve_verdicts ---------------------------------------------------------

ROWS = [{"name": "Teirm", "aliases": []}, {"name": "Carvahall", "aliases": []}]


@pytest.mark.parametrize("map_output", [
    None, {"results": None}, {"results": [{"index": 0, "status": "failed"}]},
])
def test_no_usable_result_states_nothing(map_output):
    assert resolve_verdicts(ROWS, map_output, BOOK_TEXT, ROSTER, LANG) == {}


def test_results_fold_by_index():
    map_output = {"results": [
        {"index": 1, "status": "success", "output": {
            "residents": [{"value": "Roran", "quote": ELSEWHERE}]}},
        {"index": 0, "status": "success", "output": REPLY},
    ]}
    verdicts = resolve_verdicts(ROWS, map_output, BOOK_TEXT, ROSTER, LANG)
    assert verdicts["Teirm"]["type"]["value"] == "city"
    assert verdicts["Carvahall"]["residents"][0]["value"] == "Roran"


@pytest.mark.parametrize("kind, kept", [("kingdom", True), ("city", False)])
def test_a_country_the_book_calls_something_else_is_dropped(kind, kept):
    text = f"Surda is a {kind}. The castle of Teirm stands in Surda."
    rows = [{"name": "Teirm", "aliases": []}, {"name": "Surda", "aliases": []}]
    map_output = {"results": [
        {"index": 0, "status": "success", "output": {
            "country": {"value": "Surda", "quote": "The castle of Teirm stands in Surda."}}},
        {"index": 1, "status": "success", "output": {
            "type": {"value": kind, "quote": f"Surda is a {kind}."}}},
    ]}
    verdicts = resolve_verdicts(rows, map_output, text, ROSTER, load_lang_config("en"))
    assert ("Teirm" in verdicts) is kept


@pytest.mark.parametrize("kind, kept", [("reino", True), ("ciudad", False)])
def test_the_spanish_pack_turns_the_country_gate_on(kind, kept):
    text = f"Surda es un {kind}. El castillo de Teirm está en Surda."
    rows = [{"name": "Teirm", "aliases": []}, {"name": "Surda", "aliases": []}]
    map_output = {"results": [
        {"index": 0, "status": "success", "output": {
            "country": {"value": "Surda", "quote": "El castillo de Teirm está en Surda."}}},
        {"index": 1, "status": "success", "output": {
            "type": {"value": kind, "quote": f"Surda es un {kind}."}}},
    ]}
    verdicts = resolve_verdicts(rows, map_output, text, ROSTER, load_lang_config("es"))
    assert ("Teirm" in verdicts) is kept


def test_a_lang_pack_without_the_word_lists_turns_the_gates_off():
    text = "Surda is a city. Teirm is in Surda. Jeod knew Teirm."
    rows = [{"name": "Teirm", "aliases": []}, {"name": "Surda", "aliases": []}]
    map_output = {"results": [
        {"index": 0, "status": "success", "output": {
            "country": {"value": "Surda", "quote": "Teirm is in Surda."},
            "ruler": [{"value": "Jeod", "quote": "Jeod knew Teirm."}]}},
        {"index": 1, "status": "success", "output": {
            "type": {"value": "city", "quote": "Surda is a city."}}},
    ]}
    verdicts = resolve_verdicts(rows, map_output, text, ROSTER, {})
    assert set(verdicts["Teirm"]) == {"country", "ruler"}


# --- preparation and rendering ------------------------------------------------

ENTITIES = {
    "Lord Risthart": {"canonical_name": "Lord Risthart", "type": "PERSON", "total_mentions": 9},
    "Jeod": {"canonical_name": "Jeod", "type": "PERSON", "total_mentions": 40},
    "Helen": {"canonical_name": "Helen", "type": "PERSON", "total_mentions": 60},
}


def _bundle(verdict):
    return build_entity_bundle(
        entity={"canonical_name": "Teirm", "type": "PLACE", "importance": "principal"},
        relationships=[], registries={},
        entities_by_name=ENTITIES, place_facts={"Teirm": verdict},
    )


def _claims(*names):
    return [{"value": n, "quote": "x"} for n in names]


def test_the_infobox_renders_the_four_facts():
    entity = _bundle({
        "type": {"value": "city", "quote": "x"}, "country": {"value": "Surda", "quote": "x"},
        "ruler": _claims("Lord Risthart"), "residents": _claims("Jeod", "Helen", "Nobody"),
    })
    page = {"infobox_fields": {"country": "Alagaësia", "residents": "Brom"}}
    gwp._bind_batch_fields(page, entity, {})
    fields = page["infobox_fields"]
    assert fields["type"] == "city"
    assert fields["country"] == "Surda"
    assert fields["ruler"] == "[[Lord Risthart]]"
    # Most-mentioned first; a name with no page is dropped.
    assert fields["residents"] == "[[Helen]], [[Jeod]]"


def test_an_undecided_place_clears_the_writers_guess():
    page = {"infobox_fields": dict.fromkeys(PLACE_FACTS, "a guess")}
    gwp._bind_batch_fields(page, _bundle(None), {})
    assert not set(PLACE_FACTS) & set(page["infobox_fields"])


def test_place_declares_the_slots_and_both_packs_label_them():
    assert set(PLACE_FACTS) <= set(infobox_tokens("PLACE"))
    assert [slot_label(t, "fr") for t in PLACE_FACTS] == ["Type", "Pays", "Dirigeant", "Habitants"]


def test_the_series_page_keeps_the_latest_tomes_facts():
    def tome(n, fields):
        return TomeContribution(book_id=f"0{n}-b", tome_number=n, title="t",
                                page={"infobox_fields": fields}, status=None, events=[])

    place = SeriesCharacter(
        entity_id="teirm", canonical_name="Teirm", entity_type="PLACE",
        contributions=[tome(1, {"type": "city", "ruler": "[[Jeod]]"}), tome(2, {"ruler": "[[Helen]]"})],
    )
    fields = _infobox_fields(place, "en")
    assert (fields["type"], fields["ruler"]) == ("city", "[[Helen]]")


def test_an_absent_artifact_states_nothing(tmp_path):
    assert load_place_facts(tmp_path) == {}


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


def _write_book(processing):
    registry = Registry(entities=[
        _record("Jeod", "PERSON"), _record("Nowhere", "PLACE", context=None), _record("Teirm", "PLACE"),
    ])
    (processing / "registry.json").write_text(json.dumps(registry.to_dict()), encoding="utf-8")
    (processing / "chapters.json").write_text(json.dumps({"chapters": {"c1": LIVES}}), encoding="utf-8")


def test_pre_skips_and_drops_a_stale_artifact_with_no_registry(book, monkeypatch):
    import scripts.place_facts_pre as pre

    epub, processing = book
    stale = processing / "place_facts.json"
    stale.write_text("{}", encoding="utf-8")
    assert _run(monkeypatch, pre, epub)["needs_verdict"] is False
    assert not stale.exists()


def test_pre_emits_one_item_per_place_and_post_reads_the_same_index(book, monkeypatch):
    import scripts.place_facts as post
    import scripts.place_facts_pre as pre

    epub, processing = book
    _write_book(processing)
    result = _run(monkeypatch, pre, epub)
    assert result["needs_verdict"] is True
    assert result["entities"] == [
        {"name": "Teirm", "aliases": ["Teirm"], "passages": [{"chapter": "c1", "text": LIVES}]}
    ]

    summary = _run(monkeypatch, post, epub, **{"place-facts-verdict": {"results": [
        {"index": 0, "status": "success", "output": {"residents": [{"value": "Jeod", "quote": LIVES}]}},
    ]}})
    assert summary == {"decided": 1, "roster": 1}
    assert load_place_facts(processing) == {
        "Teirm": {"residents": [{"value": "Jeod", "quote": LIVES}]}
    }


def test_pre_adds_the_passages_that_title_a_person(book, monkeypatch):
    import scripts.place_facts_pre as pre

    epub, processing = book
    _write_book(processing)
    titled, again = "Long live Lord Jeod!", "Lord Jeod slept."
    text = "\n\n".join([LIVES, again, titled, "Jeod slept."])
    (processing / "chapters.json").write_text(json.dumps({"chapters": {"c1": text}}), encoding="utf-8")
    entities = _run(monkeypatch, pre, epub)["entities"]
    assert [p["text"] for p in entities[0]["passages"]] == [LIVES, titled]
