import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import measure  # noqa: E402

ORIGINAL = {"c1": "The Duke sat down.\n\nHe was locked away in a tower for the winter."}
LINKED = {"c1": "The Duke sat down.\n\nThe Duke was locked away in a tower for the winter."}
WHERE = ("c1", 1)
SURFACES = ["Duke"]


def outcome(original, resolved, budget=1000, cap=float("inf")):
    passages = measure.book_search.select_passages(
        original, resolved, "Duke", SURFACES, [], budget_tokens=budget
    )
    return measure.outcome(original, resolved, SURFACES, WHERE, passages, cap)


def test_a_linked_paragraph_that_is_picked_is_a_hit():
    assert outcome(ORIGINAL, LINKED) == "hit"


def test_a_picked_paragraph_cut_to_a_window_is_still_a_hit():
    tail = " " + "word " * measure.book_search.MAX_PASSAGE_CHARS
    original, resolved = ({"c1": c["c1"] + tail} for c in (ORIGINAL, LINKED))
    assert outcome(original, resolved) == "hit"


def test_an_unlinked_paragraph_is_charged_to_coref_or_to_its_cap():
    assert outcome(ORIGINAL, ORIGINAL) == "not linked by coref"
    assert outcome(ORIGINAL, ORIGINAL, cap=5) == "past the coref cap"


def test_a_linked_paragraph_sharing_its_words_with_another_mention_is_dropped():
    original = {"c1": "The Duke was locked away in a tower.\n\nHe was away in a tower."}
    resolved = {"c1": "The Duke was locked away in a tower.\n\nThe Duke was away in a tower."}
    assert outcome(original, resolved) == "dropped as a duplicate"


def test_a_linked_paragraph_the_budget_cannot_hold_is_charged_to_the_budget():
    assert outcome(ORIGINAL, LINKED, budget=6) == "over the token budget"


def test_an_anchor_must_name_exactly_one_paragraph():
    assert measure.locate(ORIGINAL, {"chapter": "c1", "anchor": "in a tower"}) == WHERE
    with pytest.raises(ValueError):
        measure.locate(ORIGINAL, {"chapter": "c1", "anchor": "nowhere"})
