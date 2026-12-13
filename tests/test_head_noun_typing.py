"""STU-2303: a name's head noun types groups, battles and objects."""
from pathlib import Path

import pytest
import yaml

from scripts.entity_classification import (
    _apply_entity_overrides,
    _normalize_entity_type,
    head_noun_types,
)
from wiki_creator.lang import load_lang_config

LIBRARY = Path(__file__).resolve().parent.parent / "library"


def _typed(name: str, current: str, language: str = "en") -> str:
    cfg = load_lang_config(language)
    return _normalize_entity_type(
        {"canonical_name": name, "type": current, "source_ids": [], "aliases": []},
        {},
        geo_suffixes=frozenset(cfg["geo_suffixes"]),
        event_keywords=frozenset(cfg["event_keywords"]),
        geo_keywords=frozenset(cfg["geo_keywords"]),
        person_cue_words=frozenset(cfg["person_cue_words"]),
        place_cue_words=frozenset(cfg["place_cue_words"]),
        pronouns=frozenset(cfg["pronouns"]),
        head_nouns=head_noun_types(cfg),
        name_connectors=cfg["name_connectors"],
        determiners=cfg["determiners"],
    )


@pytest.mark.parametrize(
    ("name", "current", "expected"),
    [
        ("The Fae High Council", "PERSON", "ORG"),
        ("Courts", "PERSON", "ORG"),
        ("Council", "OTHER", "ORG"),
        ("Order", "OTHER", "FACTION"),
        ("Army", "OTHER", "FACTION"),
        ("Bone Crown", "PERSON", "OTHER"),
        ("Battle of the Burning Plains", "PLACE", "EVENT"),
        ("Battle of Farthen Dûr", "OTHER", "EVENT"),
        ("Dragon War", "PERSON", "EVENT"),
        ("Clan of the Cave Bear", "PERSON", "FACTION"),
    ],
)
def test_head_noun_retypes_mistyped_names(name, current, expected):
    assert _typed(name, current) == expected


@pytest.mark.parametrize(
    ("name", "current"),
    [
        ("Eragon", "PERSON"),
        ("Red Desert", "PLACE"),
        ("Battle", "PERSON"),
        ("Crown", "PERSON"),
        ("Courts", "PLACE"),
        ("Fae High Council", "FACTION"),
        ("Crown Prince Vehan", "PERSON"),
        ("Bone Crown", "OTHER"),
    ],
)
def test_head_noun_leaves_other_shapes_alone(name, current):
    assert _typed(name, current) == current


def test_french_head_noun_before_connector():
    assert _typed("Bataille des Plaines Ardentes", "PLACE", "fr") == "EVENT"
    assert _typed("Couronne d'os", "PERSON", "fr") == "OTHER"
    assert _typed("Haut Conseil", "PERSON", "fr") == "ORG"


def test_pack_without_head_nouns_changes_nothing():
    assert head_noun_types({}) == {}
    assert _normalize_entity_type(
        {"canonical_name": "Bone Crown", "type": "PERSON", "source_ids": []}, {}
    ) == "PERSON"


@pytest.mark.parametrize(
    ("book", "name", "current", "expected"),
    [
        ("christopher_paolini/inheritance/books/01_eragon.yaml", "Solembum", "PLACE", "PERSON"),
        ("christopher_paolini/inheritance/books/02_eldest.yaml", "Az Sweldn rak Anhûin", "PERSON", "FACTION"),
        ("christopher_paolini/inheritance/books/03_brisingr.yaml", "Az Sweldn rak Anhûin", "FACTION", "FACTION"),
        ("ashley_shuttlesworth/hollow_star_saga/books/01_a-dark-and-hollow-star.yaml", "Seelie Summer", "PERSON", "ORG"),
    ],
)
def test_book_overrides_type_names_without_a_head_noun(book, name, current, expected):
    overrides = yaml.safe_load((LIBRARY / book).read_text(encoding="utf-8"))["entity_overrides"]
    entities, _, _ = _apply_entity_overrides(
        [{"canonical_name": name, "type": current}], [], overrides
    )
    assert entities[0]["type"] == expected
