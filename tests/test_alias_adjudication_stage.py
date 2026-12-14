"""The alias-adjudication stage pair — wiring, not adjudication.

Every test here is LLM-free: the verdict either comes from the cache or arrives
as the `alias-adjudication-verdict` call stage's output in the payload (STU-589).
Neither script may reach the network — the LLM invocation lives in the pipeline
YAML now, not in Python.
"""

import io
import json

import pytest
import yaml

from scripts import alias_adjudication as stage
from scripts import alias_adjudication_pre as pre_stage
from wiki_creator.alias_adjudication import roster_rows, save_merge_cache


REVEAL = "Lillian Gordaina was Celaena Sardothien, the world's most notorious assassin."

ENTITIES = [
    {"canonical_name": "Celaena Sardothien", "type": "PERSON", "aliases": ["Celaena"],
     "source_ids": ["e1"], "relevant": True},
    {"canonical_name": "Lillian Gordaina", "type": "PERSON", "aliases": ["Lady Lillian"],
     "source_ids": ["e2"], "relevant": True},
    {"canonical_name": "Dorian", "type": "PERSON", "aliases": ["Dorian"],
     "source_ids": ["e3"], "relevant": True},
    {"canonical_name": "Endovier", "type": "PLACE", "aliases": ["Endovier"],
     "source_ids": ["e4"], "relevant": True},
]

def _full(name, mentions_by_chapter):
    return {
        "type": "PERSON",
        "raw_mentions": [name],
        "first_seen": next(iter(mentions_by_chapter)),
        "mention_count": sum(len(v) for v in mentions_by_chapter.values()),
        "mentions_by_chapter": mentions_by_chapter,
    }


PERSONS_FULL = {
    "e1": _full("Celaena Sardothien", {"C40": [REVEAL], "C02": ["Celaena bowed to Dorian."]}),
    "e2": _full("Lillian Gordaina", {"C40": [REVEAL]}),
    "e3": _full("Dorian", {"C02": ["Dorian watched Celaena Sardothien."]}),
}


@pytest.fixture
def book(tmp_path):
    """A book laid out the way paths.py expects, with persons_full.json on disk."""
    books_dir = tmp_path / "author" / "series" / "books"
    books_dir.mkdir(parents=True)
    epub = books_dir / "01-a-book.epub"
    epub.write_bytes(b"not a real epub - only the path is used")

    processing = tmp_path / "author" / "series" / "processing_output" / "01-a-book"
    processing.mkdir(parents=True)
    (processing / "persons_full.json").write_text(
        json.dumps({"persons_full": PERSONS_FULL}), encoding="utf-8"
    )
    return epub, processing


def _payload(epub, entities=None, verdict=None, spacy_model="en_core_web_lg"):
    all_stage_outputs = {
        "alias-resolution": {
            "entities": [dict(e) for e in (entities or ENTITIES)],
            "narrator": "Celaena Sardothien",
            "stats": {"merges_applied": 0},
        }
    }
    if verdict is not None:
        all_stage_outputs["alias-adjudication-verdict"] = verdict
    return {
        "additional_context": yaml.safe_dump({"file_path": str(epub), "spacy_model": spacy_model}),
        "all_stage_outputs": all_stage_outputs,
    }


def _run(monkeypatch, payload, module=stage) -> dict:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    module.main()
    return json.loads(out.getvalue())


def test_neither_script_can_shell_out():
    """The subprocess boundary is gone (STU-589): the LLM call lives in the
    pipeline YAML. A subprocess import reappearing here is the old loop back."""
    assert not hasattr(stage, "subprocess")
    assert not hasattr(pre_stage, "subprocess")


def _seed_cache(processing, merges, entities=None):
    persons = [e for e in (entities or ENTITIES) if e["type"] == "PERSON"]
    contexts = {
        "Celaena Sardothien": [REVEAL, "Celaena bowed to Dorian."],
        "Lillian Gordaina": [REVEAL],
        "Dorian": ["Dorian watched Celaena Sardothien."],
    }
    rows = roster_rows(persons, {p["canonical_name"]: contexts.get(p["canonical_name"], []) for p in persons})
    save_merge_cache(processing / "alias_adjudication.json", rows, merges)


def test_stage_merges_a_cached_pair_and_preserves_the_payload_shape(monkeypatch, book):
    epub, processing = book
    _seed_cache(processing, [{"a": "Celaena Sardothien", "b": "Lillian Gordaina",
                             "quote": REVEAL, "reason": "cover identity"}])
    result = _run(monkeypatch, _payload(epub))

    # Shape must survive: entity-classification reads this as all_stage_outputs.
    assert result["narrator"] == "Celaena Sardothien"
    assert result["stats"] == {"merges_applied": 0}

    merged = next(e for e in result["entities"] if "Lillian Gordaina" in e["aliases"])
    assert merged["aliases"] == ["Celaena", "Celaena Sardothien", "Lady Lillian", "Lillian Gordaina"]
    assert merged["alias_resolution"]["method"] == "context_adjudication"
    assert merged["alias_resolution"]["evidence"] == [
        {"method": "context_adjudication", "confidence": "medium", "snippet": REVEAL}
    ]
    assert merged["source_ids"] == ["e1", "e2"]


def test_stage_leaves_non_person_and_unmerged_entities_alone(monkeypatch, book):
    epub, processing = book
    _seed_cache(processing, [{"a": "Celaena Sardothien", "b": "Lillian Gordaina",
                             "quote": REVEAL, "reason": "cover identity"}])
    result = _run(monkeypatch, _payload(epub))

    # One merged PERSON in the pair's place, the untouched PERSON and the PLACE after it.
    assert [e["canonical_name"] for e in result["entities"]] == ["Celaena", "Dorian", "Endovier"]
    assert next(e for e in result["entities"] if e["canonical_name"] == "Endovier")["type"] == "PLACE"


def test_stage_merges_nothing_when_the_verdict_is_empty(monkeypatch, book):
    epub, processing = book
    _seed_cache(processing, [])
    result = _run(monkeypatch, _payload(epub))

    assert result["entities"] == ENTITIES


def test_stage_merges_nothing_when_the_verdict_cannot_be_obtained(monkeypatch, book, capsys):
    """No cache and no call output (child failed under on_failure: continue, or
    was skipped): merge nothing, and say so.

    STU-538's asymmetry: a false merge deletes a real character and propagates to
    every later tome; a false negative leaves two individually-correct pages.
    """
    epub, _ = book

    result = _run(monkeypatch, _payload(epub))

    assert result["entities"] == ENTITIES
    assert "no verdict" in capsys.readouterr().err


def test_stage_applies_the_call_verdict_and_caches_it(monkeypatch, book):
    epub, processing = book
    verdict = {"merge": [{"a": "Celaena Sardothien", "b": "Lillian Gordaina",
                          "quote": REVEAL, "reason": "cover identity"}]}

    result = _run(monkeypatch, _payload(epub, verdict=verdict))

    merged = next(e for e in result["entities"] if "Lillian Gordaina" in e["aliases"])
    assert merged["alias_resolution"]["method"] == "context_adjudication"
    cached = json.loads((processing / "alias_adjudication.json").read_text(encoding="utf-8"))
    assert cached["merge"] == [
        {"a": "Celaena Sardothien", "b": "Lillian Gordaina", "quote": REVEAL, "reason": "cover identity"}
    ]


def test_stage_ignores_a_verdict_for_a_roster_of_one(monkeypatch, book):
    epub, _ = book
    entities = [ENTITIES[0], ENTITIES[3]]
    assert _run(monkeypatch, _payload(epub, entities))["entities"] == entities


def test_pre_asks_for_a_verdict_when_the_cache_is_cold(monkeypatch, book):
    epub, _ = book

    result = _run(monkeypatch, _payload(epub), module=pre_stage)

    assert result["needs_verdict"] is True
    assert "Celaena Sardothien" in result["roster"]
    assert "Lillian Gordaina" in result["roster"]
    assert "Endovier" not in result["roster"]


def test_pre_skips_the_call_on_a_cache_hit(monkeypatch, book):
    epub, processing = book
    _seed_cache(processing, [])

    assert _run(monkeypatch, _payload(epub), module=pre_stage)["needs_verdict"] is False


def test_pre_skips_the_call_for_a_roster_of_one(monkeypatch, book):
    epub, _ = book
    entities = [ENTITIES[0], ENTITIES[3]]
    assert _run(monkeypatch, _payload(epub, entities), module=pre_stage)["needs_verdict"] is False


def test_a_same_named_entity_of_another_type_is_not_touched(monkeypatch, book):
    """A PERSON and a PLACE may legally share a canonical_name (STU-506); only the
    PERSON was on the roster, so only the PERSON may be folded."""
    epub, processing = book
    homonym = {"canonical_name": "Dorian", "type": "PLACE", "aliases": ["Dorian"],
               "source_ids": ["e5"], "relevant": True}
    entities = ENTITIES + [homonym]
    _seed_cache(processing, [{"a": "Celaena Sardothien", "b": "Lillian Gordaina",
                             "quote": REVEAL, "reason": "cover identity"}], entities)
    result = _run(monkeypatch, _payload(epub, entities))

    assert homonym in result["entities"]
    assert [e["type"] for e in result["entities"]] == ["PERSON", "PERSON", "PLACE", "PLACE"]


def test_stage_skips_a_second_merge_that_chains_off_the_first(monkeypatch, book, capsys):
    """A pair whose own quote binds nothing gains nothing from the pair before it."""
    epub, processing = book
    _seed_cache(processing, [
        {"a": "Celaena Sardothien", "b": "Lillian Gordaina", "quote": REVEAL, "reason": "cover identity"},
        {"a": "Lillian Gordaina", "b": "Dorian", "quote": REVEAL, "reason": "chained"},
    ])
    result = _run(monkeypatch, _payload(epub))

    assert "Dorian" in [e["canonical_name"] for e in result["entities"]]
    assert "already merged" in capsys.readouterr().err


ALICE = [
    {"canonical_name": "King", "type": "PERSON", "aliases": ["the King"],
     "source_ids": ["a1"], "relevant": True},
    {"canonical_name": "Tortoise", "type": "PERSON", "aliases": [],
     "source_ids": ["a2"], "relevant": True},
    {"canonical_name": "Mock Turtle", "type": "PERSON", "aliases": ["the Mock Turtle"],
     "source_ids": ["a3"], "relevant": True},
]


@pytest.mark.parametrize("merge", [
    # Both false merges observed on Alice (STU-2009), each quoting one side only.
    {"a": "King", "b": "Tortoise", "quote": "The judge, by the way, was the King",
     "reason": "haiku"},
    {"a": "Tortoise", "b": "Mock Turtle",
     "quote": "the Mock Turtle angrily: “really you are very dull!”",
     "reason": "athena-qwen38"},
])
def test_stage_skips_a_merge_whose_quote_names_only_one_side(monkeypatch, book, capsys, merge):
    epub, processing = book
    _seed_cache(processing, [merge], ALICE)
    result = _run(monkeypatch, _payload(epub, ALICE))

    assert [e["canonical_name"] for e in result["entities"]] == ["King", "Tortoise", "Mock Turtle"]
    assert "quote does not name Tortoise" in capsys.readouterr().err


def test_stage_keeps_a_merge_whose_quote_names_both_sides(monkeypatch, book):
    epub, processing = book
    _seed_cache(processing, [{"a": "Tortoise", "b": "Mock Turtle",
                             "quote": "The Mock Turtle was the Tortoise all along.",
                             "reason": "A was B"}], ALICE)
    result = _run(monkeypatch, _payload(epub, ALICE))

    assert len(result["entities"]) == 2


def test_stage_skips_a_merge_whose_quote_names_only_a_rank_of_one_side(monkeypatch, book, capsys):
    # Emerald City of Oz (STU-2313): clustering had glued "Captain General" onto General Blug.
    epub, processing = book
    entities = [
        {"canonical_name": "General Blug", "type": "PERSON", "aliases": ["Captain General"],
         "source_ids": ["g1"], "relevant": True},
        {"canonical_name": "Omby Amby", "type": "PERSON", "aliases": [],
         "source_ids": ["g2"], "relevant": True},
    ]
    _seed_cache(processing, [{
        "a": "General Blug", "b": "Omby Amby",
        "quote": "The escort included Omby Amby, the Captain General of Ozma's army.",
        "reason": "Title tied to named character",
    }], entities)
    result = _run(monkeypatch, _payload(epub, entities))

    assert len(result["entities"]) == 2
    assert "quote does not name General Blug" in capsys.readouterr().err


def _pair(a, b):
    return [{"canonical_name": name, "type": "PERSON", "aliases": [],
             "source_ids": [f"p{i}"], "relevant": True} for i, name in enumerate((a, b))]


@pytest.mark.parametrize("a, b, quote, spacy_model", [
    # The speaker is the unnamed side of a self-introduction (Eragon, STU-2009).
    ("Brom", "Neal", "I'm Neal, and the boy is Evan", "en_core_web_lg"),
    ("Jean Valjean", "Monsieur Madeleine",
     "Je m\u2019appelle Monsieur Madeleine, dit-il.", "fr_core_news_lg"),
    # A leading article is not part of the name (Narnia).
    ("White Witch", "The Witch",
     "the White Witch has done nothing to him for letting me go", "en_core_web_lg"),
])
def test_stage_keeps_a_merge_its_quote_binds_without_naming_both_verbatim(
    monkeypatch, book, a, b, quote, spacy_model
):
    epub, processing = book
    entities = _pair(a, b)
    _seed_cache(processing, [{"a": a, "b": b, "quote": quote, "reason": "r"}], entities)
    result = _run(monkeypatch, _payload(epub, entities, spacy_model=spacy_model))

    assert len(result["entities"]) == 1


KANSAS_QUOTE = (
    "Dorothy passed several very happy weeks in the Land of Oz as the guest of the "
    "royal Ozma, who delighted to please and interest the little Kansas girl."
)
OZ = [
    {"canonical_name": "DOROTHY", "type": "PERSON", "aliases": ["Dorothy"],
     "source_ids": ["o1"], "relevant": True},
    {"canonical_name": "Kansas", "type": "PERSON", "aliases": [],
     "source_ids": ["o2"], "relevant": True},
    {"canonical_name": "Ozma", "type": "PERSON", "aliases": [],
     "source_ids": ["o3"], "relevant": True},
]
OZ_FULL = {
    "o1": _full("Dorothy", {"C1": [KANSAS_QUOTE, "\"Oh!\" cried Dorothy."]}),
    # Every mention the extractor kept for Kansas in Ozma of Oz modifies a noun.
    "o2": _full("Kansas", {"C1": [KANSAS_QUOTE, "But if a Kansas farmer sold me to some one",
                                  "the beautiful palace on the old Kansas farm, said she"]}),
    # A name before a function word is still a name ("the Queen of Ev and her children").
    "o3": _full("Ozma", {"C1": ["they bowed to the royal Ozma and her guards"]}),
}


@pytest.fixture
def oz_book(book):
    epub, processing = book
    (processing / "persons_full.json").write_text(
        json.dumps({"persons_full": OZ_FULL}), encoding="utf-8"
    )
    return epub, processing


def _seed_oz_cache(processing, merge):
    contexts = {
        e["canonical_name"]: [m for ms in OZ_FULL[e["source_ids"][0]]["mentions_by_chapter"].values() for m in ms]
        for e in OZ
    }
    save_merge_cache(processing / "alias_adjudication.json", roster_rows(OZ, contexts), [merge])


def test_stage_skips_a_merge_with_a_side_only_ever_used_before_a_noun(
    monkeypatch, oz_book, capsys
):
    """DOROTHY = Kansas, from "the little Kansas girl" (Ozma of Oz, STU-2023)."""
    epub, processing = oz_book
    _seed_oz_cache(processing, {"a": "DOROTHY", "b": "Kansas", "quote": KANSAS_QUOTE,
                                "reason": "epithet for Dorothy, no one else"})
    result = _run(monkeypatch, _payload(epub, OZ))

    assert [e["canonical_name"] for e in result["entities"]] == ["DOROTHY", "Kansas", "Ozma"]
    assert "Kansas only ever modifies a noun" in capsys.readouterr().err


def test_stage_keeps_a_merge_between_two_names_used_as_names(monkeypatch, oz_book):
    epub, processing = oz_book
    _seed_oz_cache(processing, {"a": "DOROTHY", "b": "Ozma", "quote": KANSAS_QUOTE, "reason": "r"})
    result = _run(monkeypatch, _payload(epub, OZ))

    assert [e["canonical_name"] for e in result["entities"]] == ["DOROTHY", "Kansas"]


# --- The Road to Oz (STU-2275) ---

ROAD_PROSE = {
    "dance": "Just then Polychrome danced in, and Ozma rose to greet the Rainbow's Daughter.",
    "caption": "POLYCHROME—THE RAINBOW'S DAUGHTER \"Are you unhappy, little girl?",
    "laugh": "\"No!\" Polychrome, laughing, bowed to Dorothy.",
    "court": "\"Polly the Emperor,\" they called in jest.",
    "friends": "my new friends: the shaggy man, and Polly the Rainbow's Daughter, and Toto.",
    "bound": "Nick Chopper, the Emperor of the Winkies, was certainly a remarkable person.",
    "waltz": "a waltz in honor of Nick Chopper by King Dox.",
    "fight": "Nick Chopper and King Dox stopped fighting immediately.",
    "promise": "I promised Nick Chopper of the Winkies and King Dox of Foxville a party.",
    "callme": "\"Call me Polly,\" said Polychrome.",
    "castle": "The Emperor was proud of his new tin castle.",
    "fox": "\"We ought to be going,\" for he did not know what the King might do to Polychrome.",
    "donkey": "This polite speech pleased the King very much, and Nick Chopper laughed.",
}
ROAD = [
    {"canonical_name": name, "type": kind, "aliases": [name], "source_ids": [sid], "relevant": True}
    for name, kind, sid in (
        ("Polychrome", "PERSON", "r1"), ("Polly", "PERSON", "r2"),
        ("The Rainbow's Daughter", "PERSON", "r3"), ("Nick Chopper", "PERSON", "r4"),
        ("Emperor", "ORG", "r5"), ("King", "PERSON", "r6"), ("King Dox", "PERSON", "r7"),
    )
]
ROAD_MENTIONS = {
    "persons": {
        "r1": ("Polychrome", {"C1": ["dance", "caption", "laugh", "callme"]}),
        "r2": ("Polly", {"C2": ["friends", "court"]}),
        "r3": ("The Rainbow's Daughter", {"C1": ["dance", "caption"], "C2": ["friends"]}),
        "r4": ("Nick Chopper", {"C2": ["bound", "waltz", "fight", "promise"]}),
        "r6": ("King", {"C1": ["fox"], "C2": ["donkey"]}),
    },
    "orgs": {"r5": ("Emperor", {"C2": ["bound", "castle"]})},
}
ROAD_CHAPTERS = {
    "C1": "You must come to see King Dox.",
    "C2": "his magnificent Majesty King Kik-a-bray is at home",
}


@pytest.fixture
def road_book(book):
    epub, processing = book
    for key, entries in ROAD_MENTIONS.items():
        full = {
            sid: {**_full(name, {c: [ROAD_PROSE[k] for k in keys] for c, keys in by_chapter.items()}),
                  "type": "PERSON" if key == "persons" else "ORG"}
            for sid, (name, by_chapter) in entries.items()
        }
        (processing / f"{key}_full.json").write_text(
            json.dumps({f"{key}_full": full}), encoding="utf-8"
        )
    (processing / "chapters.json").write_text(
        json.dumps({"chapters": ROAD_CHAPTERS}), encoding="utf-8"
    )
    return epub, processing


def _merge(a, b, quote):
    return {"a": a, "b": b, "quote": quote, "reason": "r"}


def _names(result):
    return [e["canonical_name"] for e in result["entities"]]


def test_a_weak_quote_is_replaced_by_a_shown_passage_that_binds_the_pair(monkeypatch, road_book):
    weak = "Ozma rose to greet the Rainbow's Daughter"
    result = _run(monkeypatch, _payload(
        road_book[0], ROAD,
        verdict={"merge": [_merge("Polychrome", "The Rainbow's Daughter", weak)]},
    ))

    merged = next(e for e in result["entities"] if "Polychrome" in e["aliases"])
    assert "The Rainbow's Daughter" in merged["aliases"]
    assert "POLYCHROME—THE RAINBOW'S DAUGHTER" in merged["alias_resolution"]["evidence"][0]["snippet"]


def test_three_names_of_one_character_merge_into_one(monkeypatch, road_book):
    result = _run(monkeypatch, _payload(road_book[0], ROAD, verdict={"merge": [
        _merge("Polychrome", "The Rainbow's Daughter", ROAD_PROSE["caption"]),
        _merge("Polly", "The Rainbow's Daughter", ROAD_PROSE["friends"]),
        _merge("Polychrome", "Polly", ROAD_PROSE["friends"]),
    ]}))

    merged = [e for e in result["entities"] if "Polly" in e["aliases"]]
    assert len(merged) == 1
    assert {"Polychrome", "Polly", "The Rainbow's Daughter"} <= set(merged[0]["aliases"])
    assert merged[0]["source_ids"] == ["r1", "r2", "r3"]
    assert len(merged[0]["alias_resolution"]["evidence"]) == 2
    assert len(result["entities"]) == len(ROAD) - 2


def test_a_bare_title_the_extractor_called_an_org_reaches_the_judge(monkeypatch, road_book):
    epub, _ = road_book
    roster = _run(monkeypatch, _payload(epub, ROAD), module=pre_stage)["roster"]
    assert "## Emperor\n" in roster
    assert "Nick Chopper, the Emperor of the Winkies" in roster

    result = _run(monkeypatch, _payload(
        epub, ROAD, verdict={"merge": [_merge("Nick Chopper", "Emperor", ROAD_PROSE["bound"])]}
    ))
    merged = next(e for e in result["entities"] if "Emperor" in e["aliases"])
    assert (merged["canonical_name"], merged["type"]) == ("Nick Chopper", "PERSON")
    assert merged["source_ids"] == ["r4", "r5"]


def test_a_title_several_people_wear_is_left_out_of_the_merges(monkeypatch, road_book, capsys):
    epub, _ = road_book
    roster = _run(monkeypatch, _payload(epub, ROAD), module=pre_stage)["roster"]
    assert "## King\n" not in roster
    assert "## King Dox\n" in roster

    result = _run(monkeypatch, _payload(
        epub, ROAD, verdict={"merge": [_merge("King", "Nick Chopper", ROAD_PROSE["donkey"])]}
    ))
    assert "King" in _names(result) and "Nick Chopper" in _names(result)
    assert "King left out" in capsys.readouterr().err


def test_a_second_merge_of_a_name_needs_a_quote_that_binds(monkeypatch, road_book, capsys):
    """Nick Chopper = T. E., the Wogglebug's degree, rode in on Nick Chopper = Emperor."""
    result = _run(monkeypatch, _payload(road_book[0], ROAD, verdict={"merge": [
        _merge("Nick Chopper", "King Dox", ROAD_PROSE["waltz"]),
        _merge("Nick Chopper", "Emperor", ROAD_PROSE["bound"]),
    ]}))

    # The pair whose quote binds goes first, wherever the judge listed it.
    merged = next(e for e in result["entities"] if "Nick Chopper" in e["aliases"])
    assert "Emperor" in merged["aliases"] and "King Dox" not in merged["aliases"]
    assert "already merged" in capsys.readouterr().err


@pytest.mark.parametrize("key", ["fight", "promise"])
def test_a_quote_that_lists_the_two_names_merges_nothing(monkeypatch, road_book, capsys, key):
    """Both shapes merged on a live run (STU-2275): they name both sides, as STU-2009 asks."""
    result = _run(monkeypatch, _payload(road_book[0], ROAD, verdict={"merge": [
        _merge("Nick Chopper", "King Dox", ROAD_PROSE[key]),
    ]}))
    assert {"Nick Chopper", "King Dox"} <= set(_names(result))
    assert "lists them as two people" in capsys.readouterr().err


def test_a_second_merge_holds_on_a_shown_passage_that_binds_the_pair(monkeypatch, road_book):
    """The judge's quote names Polychrome alone; the caption it was shown binds the two."""
    result = _run(monkeypatch, _payload(road_book[0], ROAD, verdict={"merge": [
        _merge("Polly", "The Rainbow's Daughter", ROAD_PROSE["friends"]),
        _merge("Polychrome", "Polly", ROAD_PROSE["callme"]),
        _merge("Polychrome", "The Rainbow's Daughter", ROAD_PROSE["laugh"]),
    ]}))
    merged = [e for e in result["entities"] if "Polly" in e["aliases"]]
    assert len(merged) == 1
    assert {"Polychrome", "The Rainbow's Daughter"} <= set(merged[0]["aliases"])


def test_a_title_merges_with_one_character_only(monkeypatch, road_book, capsys):
    result = _run(monkeypatch, _payload(road_book[0], ROAD, verdict={"merge": [
        _merge("Emperor", "Nick Chopper", ROAD_PROSE["bound"]),
        _merge("Emperor", "Polly", ROAD_PROSE["court"]),
    ]}))

    assert "Polly" in _names(result)
    assert "Emperor" not in _names(result)
    assert "the title Emperor is already merged" in capsys.readouterr().err


OZMA_CHAPTER = (
    '"My name is Bill," said the yellow hen. "Bill! Why, that\'s a boy\'s name." '
    + "The hen ruffled her feathers and looked about the coop for a long while. " * 5
    + '"So Bill I\'ve always been called." "I shall call you \'Billina,\'" declared Dorothy.'
)


def _spanned(name, chapter, starts, contexts):
    return {
        **_full(name, {chapter: contexts}),
        "mention_spans_by_chapter": {
            chapter: [{"surface": name, "start": s, "end": s + len(name)} for s in starts]
        },
    }


def test_the_roster_shows_a_mention_window_its_capped_contexts_never_reached(monkeypatch, book):
    """Ozma of Oz: Bill's three kept contexts name no one; the renaming sits further on."""
    epub, processing = book
    bill = [i for i in range(len(OZMA_CHAPTER)) if OZMA_CHAPTER.startswith("Bill", i)
            and not OZMA_CHAPTER.startswith("Billina", i)]
    billina = OZMA_CHAPTER.index("Billina")
    (processing / "chapters.json").write_text(
        json.dumps({"chapters": {"C1": OZMA_CHAPTER}}), encoding="utf-8"
    )
    (processing / "persons_full.json").write_text(json.dumps({"persons_full": {
        "b1": _spanned("Bill", "C1", bill[:2], ['"My name is Bill," said the yellow hen.']),
        "b2": _spanned("Billina", "C1", [billina], ["I shall call you 'Billina.'"]),
        "b3": _spanned("Dorothy", "C1", [OZMA_CHAPTER.index("Dorothy")], ["declared Dorothy."]),
    }}), encoding="utf-8")
    entities = [
        {"canonical_name": name, "type": "PERSON", "aliases": [name], "source_ids": [sid],
         "relevant": True}
        for name, sid in (("Bill", "b1"), ("Billina", "b2"), ("Dorothy", "b3"))
    ]

    roster = _run(monkeypatch, _payload(epub, entities), module=pre_stage)["roster"]

    bill_row = roster.split("## Bill\n")[1].split("## ")[0]
    assert "call you 'Billina,'" in bill_row


KANSAS_CHAPTER = (
    KANSAS_QUOTE + " But if a Kansas farmer sold me to some one, I would mind it. "
    + "The hens clucked about the yard all morning. " * 8
    + '"Wait for me!" cried Kansas.'
)


@pytest.mark.parametrize("named_later, merged", [(True, True), (False, False)])
def test_the_attributive_gate_reads_every_mention_span_not_the_kept_contexts(
    monkeypatch, book, named_later, merged
):
    """Kansas's kept contexts all modify a noun; a later span uses it as a name (STU-2316)."""
    epub, processing = book
    starts = [i for i in range(len(KANSAS_CHAPTER)) if KANSAS_CHAPTER.startswith("Kansas", i)]
    (processing / "chapters.json").write_text(
        json.dumps({"chapters": {"C1": KANSAS_CHAPTER}}), encoding="utf-8"
    )
    (processing / "persons_full.json").write_text(json.dumps({"persons_full": {
        "o1": _spanned("Dorothy", "C1", [0], [KANSAS_QUOTE]),
        "o2": _spanned("Kansas", "C1", starts if named_later else starts[:-1],
                       [KANSAS_QUOTE, "But if a Kansas farmer sold me to some one"]),
        "o3": _spanned("Ozma", "C1", [KANSAS_QUOTE.index("Ozma")], [KANSAS_QUOTE]),
    }}), encoding="utf-8")

    result = _run(monkeypatch, _payload(epub, OZ, verdict={"merge": [
        _merge("DOROTHY", "Kansas", KANSAS_QUOTE),
    ]}))

    assert len(result["entities"]) == (2 if merged else 3)


@pytest.mark.parametrize("quote, later, merged", [
    ("Dorothy smiled as Kansas laughed.", "Then when Kansas ran to the gate, she followed.", True),
    ("Dorothy smiled at the little Kansas girl.", "But if a Kansas farmer sold me, I would mind it.",
     False),
])
def test_a_verb_after_the_name_is_not_a_modified_noun(monkeypatch, book, quote, later, merged):
    """"as Kansas laughed" uses Kansas as a name; "the little Kansas girl" does not (STU-2324)."""
    epub, processing = book
    chapter = quote + " The hens clucked about the yard all morning." * 8 + " " + later
    starts = [i for i in range(len(chapter)) if chapter.startswith("Kansas", i)]
    (processing / "chapters.json").write_text(
        json.dumps({"chapters": {"C1": chapter}}), encoding="utf-8"
    )
    (processing / "persons_full.json").write_text(json.dumps({"persons_full": {
        "o1": _spanned("Dorothy", "C1", [0], [quote]),
        "o2": _spanned("Kansas", "C1", starts, [quote, later]),
        "o3": _spanned("Ozma", "C1", [], []),
    }}), encoding="utf-8")

    result = _run(monkeypatch, _payload(epub, OZ, verdict={"merge": [
        _merge("DOROTHY", "Kansas", quote),
    ]}))

    assert len(result["entities"]) == (2 if merged else 3)
