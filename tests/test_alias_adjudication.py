import json

from wiki_creator.alias_adjudication import (
    SNIPPET_CHARS,
    SNIPPETS_PER_ENTITY,
    binding_passage,
    is_shared_title,
    load_cached_merges,
    parse_merge_verdict,
    render_roster,
    roster_rows,
    save_merge_cache,
    select_snippets,
)
from wiki_creator.lang import load_lang_config


def _entity(name, aliases=()):
    return {"canonical_name": name, "type": "PERSON", "aliases": list(aliases) or [name]}


# --- select_snippets ---


def test_a_snippet_naming_nobody_else_is_dropped():
    """A sentence naming only its own entity can confirm the entity exists, nothing more."""
    kept = select_snippets(
        ["Celaena walked alone.", "Celaena bowed to Dorian."],
        own_names={"Celaena"},
        roster_names={"Celaena", "Dorian"},
    )
    assert kept == ["Celaena bowed to Dorian."]


OZ_NAMES = {
    "Nick Chopper", "Tin Woodman", "Emperor", "Dorothy", "Toto", "Scarecrow", "Ozma",
    "Polly", "Polychrome", "The Rainbow's Daughter", "King", "King Dox",
}
BINDING = "Nick Chopper, the Emperor of the Winkies, was certainly a remarkable person."


def test_a_passage_that_binds_two_names_beats_a_guest_list():
    """The guest lists took every slot of the Tin Woodman's row (The Road to Oz)."""
    guests = [
        f"Nick Chopper greeted them on day {i}: Dorothy, Toto, the Scarecrow, Ozma and the Emperor."
        for i in range(SNIPPETS_PER_ENTITY + 1)
    ]
    kept = select_snippets([*guests, BINDING], {"Nick Chopper", "Tin Woodman"}, OZ_NAMES)
    assert kept[0] == BINDING


def test_one_companion_does_not_take_every_slot():
    met = [f"Nick Chopper saw Dorothy, day {i}." for i in range(SNIPPETS_PER_ENTITY)]
    bound = "Nick Chopper sat on the throne, and they bowed low to the Emperor."
    assert bound in select_snippets([*met, bound], {"Nick Chopper"}, OZ_NAMES)


def test_two_names_held_by_a_connector_bind_nothing():
    kept = select_snippets(
        ["Polychrome and Dorothy ran.", "Polychrome was by now what they called Polly."],
        {"Polychrome"}, OZ_NAMES, connectors=["and"],
    )
    assert kept[0] == "Polychrome was by now what they called Polly."


def test_a_long_passage_is_cut_around_the_two_names():
    """Cut from its start, the binding sentence of a three-sentence passage was lost."""
    passage = "He patted the curly head tenderly and turned to shake hands. " * 8 + BINDING
    kept = select_snippets([passage], {"Nick Chopper"}, OZ_NAMES)
    assert "Nick Chopper, the Emperor" in kept[0]
    assert len(kept[0]) <= SNIPPET_CHARS
    assert kept[0] in passage


def test_a_name_inside_a_longer_one_is_not_a_mention_of_it():
    assert select_snippets(["They saw King Dox."], {"King Dox", "Dox"}, OZ_NAMES | {"Dox"}) == []


# --- is_shared_title ---


def test_a_title_worn_by_two_people_is_shared():
    chapters = ["You must come to see King Dox.", "his Majesty King Kik-a-bray is at home"]
    assert is_shared_title("king", {"king", "king dox", "kikabray"}, chapters)


def test_a_title_worn_by_one_person_under_two_spellings_is_not_shared():
    chapters = ["the Princess Langwidere", "PRINCESS LANGWIDERE AND DOROTHY", "The Princess smiled."]
    assert not is_shared_title("princess", {"princess", "princess langwidere"}, chapters)


def test_a_roster_name_built_on_the_title_is_a_bearer():
    chapters = ["sold to the Nome King by King Evoldo"]
    assert is_shared_title("king", {"king", "nome king"}, chapters)


# --- binding_passage ---

ARTICLES = ["the", "a"]
CONNECTORS = ["and", "to"]


def test_a_passage_setting_one_name_against_the_other_binds_them():
    for passage in (
        "my new friends: the shaggy man, and Polly the Rainbow's Daughter, and Toto.",
        "POLLY—THE RAINBOW'S DAUGHTER",
        "Polly the Rainbow's Daughter danced.",
    ):
        assert binding_passage(
            ["Polly"], ["The Rainbow's Daughter"], [passage], ARTICLES, connectors=CONNECTORS
        ) == passage


def test_a_comma_binds_an_apposition_in_a_chosen_quote():
    for passage in ("Polly, the Rainbow's Daughter, laughed.", "said Polly, the Rainbow's Daughter."):
        assert binding_passage(
            ["Polly"], ["The Rainbow's Daughter"], [passage], ARTICLES, comma=True
        ) == passage


def test_a_list_quote_does_not_bind_its_last_two_names():
    quote = "Dorothy, Polly, the Rainbow's Daughter"
    assert binding_passage(
        ["Polly"], ["The Rainbow's Daughter"], [quote], ARTICLES, comma=True, connectors=CONNECTORS
    ) is None


def test_a_double_object_does_not_bind_two_people():
    assert binding_passage(
        ["Polly"], ["The Emperor"], ["He gave Polly the Emperor's crown."], ARTICLES,
        comma=True, connectors=CONNECTORS,
    ) is None
    assert binding_passage(
        ["Dorothy"], ["The Scarecrow"], ["Ozma showed Dorothy the Scarecrow."], ARTICLES,
        comma=True, connectors=CONNECTORS,
    ) is None


def test_a_coordinated_double_object_does_not_bind_two_people():
    for passage in (
        "Ozma showed Toto and Dorothy the Scarecrow.",
        "Ozma showed Toto, Betsy and Dorothy the Scarecrow.",
        "Ozma showed the dog and Dorothy the Scarecrow.",
        "Ozma showed the old dog, Toto and Dorothy the Scarecrow.",
    ):
        assert binding_passage(
            ["Dorothy"], ["The Scarecrow"], [passage], ARTICLES,
            comma=True, connectors=CONNECTORS,
        ) is None


def test_a_list_after_a_connector_still_binds():
    passage = "He went to Oz and Polly the Rainbow's Daughter danced."
    assert binding_passage(
        ["Polly"], ["The Rainbow's Daughter"], [passage], ARTICLES, connectors=CONNECTORS
    ) == passage


def test_two_characters_who_share_a_passage_are_not_bound():
    shared = [
        "Polly danced in, and Ozma rose to greet the Rainbow's Daughter.",
        "Polly and the Rainbow's Daughter laughed.",
        "Dorothy, Polly, the Rainbow's Daughter",
    ]
    assert binding_passage(["Polly"], ["The Rainbow's Daughter"], shared, ARTICLES) is None


RENAMINGS = load_lang_config("en")["renamings"]
BILLINA = [
    "\"It isn't Bill, it's Billina; and you're talking slang, which is very undig'n'fied,\""
    " said Dorothy, reprovingly.",
    "So Bill I've always been called, and Bill is my name.\" \"But it's all wrong, you know,\""
    " declared Dorothy, earnestly; \"and, if you don't mind, I shall call you 'Billina.' ...\"",
]


def test_a_passage_giving_one_name_as_the_other_binds_them():
    for passage in BILLINA:
        assert binding_passage(
            ["Bill"], ["Billina", "BILLINA"], [passage], ARTICLES,
            connectors=CONNECTORS, renamings=RENAMINGS,
        ) == passage


def test_a_name_someone_else_made_into_another_binds_them():
    passage = "\"My name's Bill, but the hens made it Billina when I hatched.\""
    assert binding_passage(
        ["Bill"], ["Billina"], [passage], ARTICLES,
        connectors=CONNECTORS, renamings=RENAMINGS,
    ) == passage


def test_a_renaming_gap_does_not_span_far_apart_clauses():
    filler = " They walked on through the long grass and the bright fields." * 3
    passage = f"\"Bill is my name,\" said the hen.{filler} \"I shall call you Billina.\""
    assert binding_passage(
        ["Bill"], ["Billina"], [passage], ARTICLES,
        connectors=CONNECTORS, renamings=RENAMINGS,
    ) is None


def test_a_french_renaming_binds_the_pair():
    renamings = load_lang_config("fr")["renamings"]
    for passage in (
        "« Ce n'est pas Bill, c'est Billina », dit Dorothée.",
        "« Je m'appelle Bill, mais je vais vous appeler Billina », dit Dorothée.",
        "« Je m'appelle Bill, et moi je vais t'appeler 'Billina'. »",
    ):
        assert binding_passage(
            ["Bill"], ["Billina"], [passage], ARTICLES,
            connectors=CONNECTORS, renamings=renamings,
        ) == passage
    assert binding_passage(
        ["Bill"], ["Billina"], ["Bill et Billina marchaient."], ARTICLES,
        connectors=CONNECTORS, renamings=renamings,
    ) is None


def test_a_renaming_needs_both_names():
    assert binding_passage(
        ["Garzhvog"], ["Uluthrek"], ["\"Why did Garzhvog call you Uluthrek?\""], ARTICLES,
        connectors=CONNECTORS, renamings=RENAMINGS,
    ) is None
    assert binding_passage(
        ["Bill"], ["Billina"], ["Bill and Billina walked on."], ARTICLES,
        connectors=CONNECTORS, renamings=RENAMINGS,
    ) is None


def test_selection_is_capped():
    snippets = [f"Celaena met Dorian, day {i}." for i in range(20)]
    kept = select_snippets(snippets, own_names={"Celaena"}, roster_names={"Celaena", "Dorian"})
    assert len(kept) == SNIPPETS_PER_ENTITY


def test_an_alias_of_the_entity_does_not_count_as_another_character():
    kept = select_snippets(
        ["Lady Lillian is Lillian Gordaina."],
        own_names={"Lillian Gordaina", "Lady Lillian"},
        roster_names={"Lillian Gordaina", "Lady Lillian", "Dorian"},
    )
    assert kept == []


# --- roster_rows / render_roster ---


def test_rows_carry_aliases_and_selected_snippets():
    entities = [_entity("Celaena Sardothien", ["Celaena Sardothien", "Celaena"]), _entity("Dorian")]
    rows = roster_rows(
        entities,
        {"Celaena Sardothien": ["Celaena greeted Dorian."], "Dorian": ["Dorian left."]},
    )
    assert rows[0] == {
        "name": "Celaena Sardothien",
        "aliases": ["Celaena"],
        "snippets": ["Celaena greeted Dorian."],
    }
    assert rows[1]["snippets"] == []


def test_render_names_every_roster_entry_as_a_heading():
    rows = [{"name": "Celaena", "aliases": ["Sardothien"], "snippets": ["Celaena met Dorian."]}]
    rendered = render_roster(rows)
    assert "## Celaena (also called: Sardothien)" in rendered
    assert "- Celaena met Dorian." in rendered


# --- parse_merge_verdict ---


def _rows():
    return [
        {
            "name": "Celaena Sardothien",
            "aliases": [],
            "snippets": ["Lillian Gordaina was Celaena Sardothien, the world's most notorious assassin."],
        },
        {"name": "Lillian Gordaina", "aliases": [], "snippets": ["Kaltain watched Lillian Gordaina dance."]},
        {"name": "Dorian", "aliases": [], "snippets": ["Dorian watched Celaena Sardothien."]},
    ]


def _verdict(**entry):
    return {"merge": [entry]}


def test_a_quote_grounded_in_the_snippets_is_kept():
    verdict = _verdict(
        a="Celaena Sardothien",
        b="Lillian Gordaina",
        quote="Lillian Gordaina was Celaena Sardothien",
        reason="cover identity",
    )
    assert parse_merge_verdict(verdict, _rows()) == [
        {
            "a": "Celaena Sardothien",
            "b": "Lillian Gordaina",
            "quote": "Lillian Gordaina was Celaena Sardothien",
            "reason": "cover identity",
        }
    ]


def test_a_quote_absent_from_the_snippets_is_discarded():
    """The model has read these novels; a merge it cannot ground in this run's text
    comes from its memory of the plot, and nothing downstream could tell the difference."""
    verdict = _verdict(
        a="Celaena Sardothien",
        b="Dorian",
        quote="Dorian is secretly Celaena",
        reason="invented",
    )
    assert parse_merge_verdict(verdict, _rows()) == []


def test_quote_matching_ignores_whitespace_and_case():
    verdict = _verdict(
        a="Celaena Sardothien",
        b="Lillian Gordaina",
        quote="lillian gordaina   was\nCelaena Sardothien",
        reason="cover identity",
    )
    assert len(parse_merge_verdict(verdict, _rows())) == 1


def test_a_name_absent_from_the_roster_is_discarded():
    verdict = _verdict(
        a="Celaena Sardothien",
        b="Elentiya",
        quote="Lillian Gordaina was Celaena Sardothien",
        reason="hallucinated",
    )
    assert parse_merge_verdict(verdict, _rows()) == []


def test_a_merge_without_a_quote_is_discarded():
    verdict = _verdict(a="Celaena Sardothien", b="Lillian Gordaina", quote="", reason="obvious")
    assert parse_merge_verdict(verdict, _rows()) == []


def test_the_same_pair_twice_is_returned_once():
    payload = {
        "merge": [
            {"a": "Celaena Sardothien", "b": "Lillian Gordaina", "quote": "was Celaena Sardothien", "reason": "x"},
            {"a": "Lillian Gordaina", "b": "Celaena Sardothien", "quote": "was Celaena Sardothien", "reason": "x"},
        ]
    }
    assert len(parse_merge_verdict(payload, _rows())) == 1


def test_a_json_string_reply_is_parsed():
    verdict = json.dumps(
        _verdict(
            a="Celaena Sardothien",
            b="Lillian Gordaina",
            quote="Lillian Gordaina was Celaena Sardothien",
            reason="cover identity",
        )
    )
    assert len(parse_merge_verdict(verdict, _rows())) == 1


def test_an_unparseable_reply_merges_nothing():
    for payload in ("not json", None, [], {"drop": []}, {"merge": "everything"}, {"merge": ["x"]}):
        assert parse_merge_verdict(payload, _rows()) == []


# --- cache ---


def test_cache_round_trips(tmp_path):
    path = tmp_path / "alias_adjudication.json"
    rows = _rows()
    merges = [{"a": "Celaena Sardothien", "b": "Lillian Gordaina", "quote": "q", "reason": "r"}]
    save_merge_cache(path, rows, merges)
    assert load_cached_merges(path, rows) == merges


def test_a_verdict_for_a_different_roster_is_not_replayed(tmp_path):
    """WIKI_MAX_CHAPTERS and every upstream extraction fix reshape the roster."""
    path = tmp_path / "alias_adjudication.json"
    save_merge_cache(path, _rows(), [])
    assert load_cached_merges(path, _rows()[:2]) is None


def test_a_missing_cache_is_not_an_error(tmp_path):
    assert load_cached_merges(tmp_path / "absent.json", _rows()) is None
