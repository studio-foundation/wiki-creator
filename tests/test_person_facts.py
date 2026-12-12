"""STU-783: a PERSON infobox states gender, age, occupation, residence, hair and
eyes, each grounded in a sentence of the book."""
import io
import json

import pytest
import yaml

import scripts.generate_wiki_pages as gwp
from scripts.person_facts import resolve_verdicts
from scripts.wiki_preparation import build_entity_bundle, load_person_facts
from wiki_creator.lang import load_lang_config
from wiki_creator.page_templates import infobox_tokens, slot_label
from wiki_creator.person_facts import PERSON_FACTS, parse_person_verdict, passage_keywords
from wiki_creator.registry import EntityRecord, Mention, Registry
from wiki_creator.series import SeriesCharacter, TomeContribution
from wiki_creator.series_pages import _infobox_fields

GENDER = "Maren lifted her lantern."
AGE = "Maren was nineteen years old."
JOB = "Maren, the blacksmith of the valley, said nothing."
HOME = "Maren had lived in Oldford all winter."
LOOKS = "Maren pushed back her red hair. Her eyes were green."
CO_MENTION = "Maren rode to Oldford with nineteen green banners and a red cloak."
OTHER = "Tobin was forty years old."
BOOK_TEXT = "\n".join([GENDER, AGE, JOB, HOME, LOOKS, CO_MENTION, OTHER])
PLACES = {"oldford": "Oldford Town"}
EN = load_lang_config("en")

REPLY = {
    "gender": {"value": "Female", "quote": GENDER},
    "age": {"value": "nineteen", "quote": AGE},
    "occupation": {"value": "blacksmith", "quote": JOB},
    "residence": {"value": "Oldford", "quote": HOME},
    "hair": {"value": "red", "quote": LOOKS},
    "eyes": {"value": "green", "quote": LOOKS},
}


def _parse(**claims):
    return parse_person_verdict(claims, "Maren", [], BOOK_TEXT, PLACES, EN)


# --- parse_person_verdict -----------------------------------------------------


def test_a_grounded_reply_survives_whole():
    assert {fact: claim["value"] for fact, claim in _parse(**REPLY).items()} == {
        "gender": "female", "age": "nineteen", "occupation": "blacksmith",
        "residence": "Oldford Town", "hair": "red", "eyes": "green",
    }


@pytest.mark.parametrize("fact, value", [
    ("age", "nineteen"), ("residence", "Oldford"), ("hair", "red"), ("eyes", "green"),
])
def test_a_quote_that_only_mentions_the_value_is_rejected(fact, value):
    assert _parse(**{fact: {"value": value, "quote": CO_MENTION}}) == {}


@pytest.mark.parametrize("value, quote", [
    ("male", GENDER),    # the quote's only gendered word is "her"
    ("female", AGE),     # no gendered word at all
    ("unknown", GENDER),
])
def test_a_gender_its_quote_does_not_state_is_rejected(value, quote):
    assert _parse(gender={"value": value, "quote": quote}) == {}


def test_a_title_states_a_gender():
    text = "Mrs. Beaver poured the tea."
    reply = {"gender": {"value": "female", "quote": text}}
    assert parse_person_verdict(reply, "Mrs. Beaver", [], text, {}, EN)["gender"]["value"] == "female"


@pytest.mark.parametrize("lang, quote", [
    ("en", "Miss Wren came in."), ("es", "La señorita Wren entró."), ("fr", "Mlle Wren entra."),
])
def test_a_feminine_rank_states_female(lang, quote):
    reply = {"gender": {"value": "female", "quote": quote}}
    assert parse_person_verdict(reply, "Wren", [], quote, {}, load_lang_config(lang))


@pytest.mark.parametrize("quote, grounded", [
    ("Élise m'a souri.", False),         # an elided "m'" is not the title "M."
    ("Élise s'assit, on lui parla.", False),  # "lui" is either gender
    ("M. Élise entra.", True),
])
def test_a_french_quote_states_male_only_with_a_male_word(quote, grounded):
    reply = {"gender": {"value": "male", "quote": quote}}
    facts = parse_person_verdict(reply, "Élise", [], quote, {}, load_lang_config("fr"))
    assert bool(facts) is grounded


@pytest.mark.parametrize("lang, value, quote", [
    ("fr", "male", "Mr Wren entra."), ("en", "female", "Ms Wren came in."),
])
def test_a_title_without_its_dot_states_a_gender(lang, value, quote):
    reply = {"gender": {"value": value, "quote": quote}}
    assert parse_person_verdict(reply, "Wren", [], quote, {}, load_lang_config(lang))


WITCH = "Now the Wicked Witch of the West had but one eye, yet that was as powerful as a telescope"
TOTO = "Toto was a little black dog, with long silky hair and small black eyes"
AUNT_EM = "It had taken the sparkle from Aunt Em's eyes and left them a sober gray"


@pytest.mark.parametrize("name, value, quote, kept", [
    ("Wicked Witch", "one", WITCH, False),  # STU-2251: a count is not a colour
    ("Toto", "black", TOTO, True),
    ("Aunt Em", "sober gray", AUNT_EM, True),
])
def test_an_eye_value_must_be_a_colour(name, value, quote, kept):
    facts = parse_person_verdict({"eyes": {"value": value, "quote": quote}}, name, [], quote, {}, EN)
    assert ("eyes" in facts) is kept


def test_a_french_eye_colour_is_kept():
    quote = "Élise avait les yeux bleus."
    reply = {"eyes": {"value": "bleus", "quote": quote}}
    facts = parse_person_verdict(reply, "Élise", [], quote, {}, load_lang_config("fr"))
    assert facts["eyes"]["value"] == "bleus"


def test_a_quote_the_book_does_not_contain_is_rejected():
    assert _parse(hair={"value": "red", "quote": "Maren had red hair."}) == {}


def test_a_quote_about_another_character_is_rejected():
    assert _parse(age={"value": "forty", "quote": OTHER}) == {}


def test_a_place_off_the_roster_is_not_a_residence():
    assert parse_person_verdict(REPLY, "Maren", [], BOOK_TEXT, {}, EN).keys() == set(PERSON_FACTS) - {"residence"}


def test_a_pack_without_the_words_keeps_only_the_ungated_fact():
    assert set(parse_person_verdict(REPLY, "Maren", [], BOOK_TEXT, PLACES, {})) == {"occupation"}


@pytest.mark.parametrize("payload", ["not json", None, 42, {}, {"gender": "female", "age": ["19"], "hair": None}])
def test_a_malformed_reply_states_nothing(payload):
    assert parse_person_verdict(payload, "Maren", [], BOOK_TEXT, PLACES, EN) == {}


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_both_packs_supply_every_gated_word_list(lang):
    cfg = load_lang_config(lang)
    assert all(cfg["person_fact_words"][f] for f in ("male", "female", "age", "hair", "eyes", "residence"))
    assert cfg["eye_colours"]
    assert cfg["animal_kinds"]
    # A gender word is in nearly every passage: as a keyword it would rank none.
    assert not set(cfg["person_fact_words"]["male"]) & set(passage_keywords(cfg))


# --- resolve_verdicts ---------------------------------------------------------

ROWS = [{"name": "Maren", "aliases": []}, {"name": "Tobin", "aliases": []}]


@pytest.mark.parametrize("map_output", [
    None, {"results": None}, {"results": [{"index": 0, "status": "failed"}]},
])
def test_no_usable_result_states_nothing(map_output):
    assert resolve_verdicts(ROWS, map_output, BOOK_TEXT, PLACES, EN) == {}


HENRY = "Dorothy lived with Uncle Henry, who was a farmer, and Aunt Em, who was the farmer's wife."
TOTO_FACTS = "\n".join([TOTO, HENRY])


def test_an_occupation_that_is_the_characters_kind_is_dropped():
    # STU-2252: Toto's "dog" is what he is, not his work.
    rows = [{"name": "Toto", "aliases": []}, {"name": "Uncle Henry", "aliases": []}]
    map_output = {"results": [
        {"index": 0, "status": "success", "output": {"occupation": {"value": "dog", "quote": TOTO}}},
        {"index": 1, "status": "success", "output": {"occupation": {"value": "farmer", "quote": HENRY}}},
    ]}
    verdicts = resolve_verdicts(rows, map_output, TOTO_FACTS, {}, EN)
    assert "Toto" not in verdicts
    assert verdicts["Uncle Henry"]["occupation"]["value"] == "farmer"


def test_an_occupation_that_is_the_species_verdict_is_dropped():
    quote = "Garzhvog was an Urgal, and a war chief among them."
    reply = {"occupation": {"value": "Urgal", "quote": quote}}
    assert parse_person_verdict(reply, "Garzhvog", [], quote, {}, EN, species="Urgal") == {}
    assert parse_person_verdict(reply, "Garzhvog", [], quote, {}, EN)["occupation"]["value"] == "Urgal"


def test_a_french_occupation_is_kept():
    quote = "M. Carré-Lamadon, propriétaire de trois filatures, était un homme considérable."
    reply = {"occupation": {"value": "propriétaire de trois filatures", "quote": quote}}
    facts = parse_person_verdict(reply, "M. Carré-Lamadon", [], quote, {}, load_lang_config("fr"))
    assert facts["occupation"]["value"] == "propriétaire de trois filatures"


def test_results_fold_by_index():
    map_output = {"results": [
        {"index": 1, "status": "success", "output": {"age": {"value": "forty", "quote": OTHER}}},
        {"index": 0, "status": "success", "output": REPLY},
    ]}
    verdicts = resolve_verdicts(ROWS, map_output, BOOK_TEXT, PLACES, EN)
    assert verdicts["Maren"]["age"]["value"] == "nineteen"
    assert verdicts["Tobin"]["age"]["value"] == "forty"


# --- preparation and rendering ------------------------------------------------

VERDICT = {fact: {"value": value, "quote": "x"} for fact, value in {
    "gender": "female", "age": "nineteen", "occupation": "blacksmith",
    "residence": "Oldford Town", "hair": "red", "eyes": "green",
}.items()}


def _bundle(verdict, etype="PLACE"):
    return build_entity_bundle(
        entity={"canonical_name": "Maren", "type": "PERSON", "importance": "principal"},
        relationships=[], registries={},
        entities_by_name={"Oldford Town": {"canonical_name": "Oldford Town", "type": etype}},
        person_facts={"Maren": verdict},
    )


@pytest.mark.parametrize("lang, gender", [("en", "Female"), ("fr", "Féminin")])
def test_the_infobox_renders_the_six_facts(lang, gender):
    page = {"infobox_fields": {"age": "a guess", "eyes": "blue"}}
    gwp._bind_batch_fields(page, _bundle(VERDICT), {"generation": {"output_language": lang}})
    assert {fact: page["infobox_fields"][fact] for fact in PERSON_FACTS} == {
        "gender": gender, "age": "nineteen", "occupation": "blacksmith",
        "residence": "[[Oldford Town]]", "hair": "red", "eyes": "green",
    }


def test_a_residence_that_is_not_a_place_on_the_wiki_is_dropped():
    assert "residence" not in _bundle(VERDICT, etype="ORG")["person_facts"]


def test_a_residence_on_a_collated_place_renders_no_link():
    """STU-2297: a collated place has no page, so its link would be dead."""
    bundle = build_entity_bundle(
        entity={"canonical_name": "Maren", "type": "PERSON", "importance": "principal"},
        relationships=[], registries={},
        entities_by_name={"Oldford Town": {"canonical_name": "Oldford Town", "type": "PLACE"}},
        person_facts={"Maren": VERDICT},
        paged_names={"Maren"},
    )
    page = {"infobox_fields": {}}
    gwp._bind_batch_fields(page, bundle, {})
    assert "residence" not in page["infobox_fields"]
    assert not any("[[" in str(v) for v in page["infobox_fields"].values())


def test_an_undecided_character_clears_the_writers_guess():
    page = {"infobox_fields": dict.fromkeys(PERSON_FACTS, "a guess")}
    gwp._bind_batch_fields(page, _bundle(None), {})
    assert not set(PERSON_FACTS) & set(page["infobox_fields"])


def test_person_declares_the_slots_and_both_packs_label_them():
    assert set(PERSON_FACTS) <= set(infobox_tokens("PERSON"))
    assert [slot_label(t, "fr") for t in PERSON_FACTS] == [
        "Genre", "Âge", "Profession", "Cheveux", "Yeux", "Résidence"]


def test_the_series_page_keeps_the_latest_tomes_facts():
    def tome(n, fields):
        return TomeContribution(book_id=f"0{n}-b", tome_number=n, title="t",
                                page={"infobox_fields": fields}, status=None, events=[])

    person = SeriesCharacter(
        entity_id="maren", canonical_name="Maren", entity_type="PERSON",
        contributions=[tome(1, {"gender": "Female", "age": "nineteen"}), tome(2, {"age": "twenty"})],
    )
    fields = _infobox_fields(person, "en")
    assert (fields["gender"], fields["age"]) == ("Female", "twenty")


def test_an_absent_artifact_states_nothing(tmp_path):
    assert load_person_facts(tmp_path) == {}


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
        _record("Oldford", "PLACE"), _record("Nobody", "PERSON", context=None), _record("Maren", "PERSON"),
    ])
    (processing / "registry.json").write_text(json.dumps(registry.to_dict()), encoding="utf-8")
    (processing / "chapters.json").write_text(json.dumps({"chapters": {"c1": HOME}}), encoding="utf-8")


def test_pre_skips_and_drops_a_stale_artifact_with_no_registry(book, monkeypatch):
    import scripts.person_facts_pre as pre

    epub, processing = book
    stale = processing / "person_facts.json"
    stale.write_text("{}", encoding="utf-8")
    assert _run(monkeypatch, pre, epub)["needs_verdict"] is False
    assert not stale.exists()


def test_pre_emits_one_item_per_character_and_post_reads_the_same_index(book, monkeypatch):
    import scripts.person_facts as post
    import scripts.person_facts_pre as pre

    epub, processing = book
    _write_book(processing)
    result = _run(monkeypatch, pre, epub)
    assert result["needs_verdict"] is True
    assert result["entities"] == [
        {"name": "Maren", "aliases": ["Maren"], "passages": [{"chapter": "c1", "text": HOME}]}
    ]

    summary = _run(monkeypatch, post, epub, **{"person-facts-verdict": {"results": [
        {"index": 0, "status": "success", "output": {"residence": {"value": "Oldford", "quote": HOME}}},
    ]}})
    assert summary == {"decided": 1, "roster": 1}
    assert load_person_facts(processing) == {"Maren": {"residence": {"value": "Oldford", "quote": HOME}}}
