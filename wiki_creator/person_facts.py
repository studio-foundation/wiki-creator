"""Decide a PERSON's infobox facts: gender, age, occupation, residence, hair and
eyes (STU-783).

`place_facts`' shape over the PERSON roster: code picks the passages, one call per
character answers all six, and every claim must be grounded in a verbatim quote.

`residence` is asked here and not read off the relation graph, which only types
PERSON pairs.

Every helper fails toward an omitted slot: all six are OPT.
"""

from __future__ import annotations

import json
import re

from wiki_creator.entity_status import grounded_name
from wiki_creator.roster import is_quoted, normalize, quote_names_entity, quote_names_value

ARTIFACT_VERSION = 1

GENDERS = ("male", "female")
TEXT_FACTS = ("age", "occupation", "hair", "eyes")
PERSON_FACTS = ("gender", *TEXT_FACTS, "residence")
# The facts whose quote must also hold one of the lang pack's `person_fact_words`:
# on PLACE facts, a quote that only names both was the whole error (STU-2240).
_WORD_GATED = ("age", "hair", "eyes", "residence")


def passage_keywords(lang_cfg: dict) -> list[str]:
    """What makes a passage worth reading first. The gender words are left out:
    they are in nearly every passage, so they would rank none."""
    words = lang_cfg.get("person_fact_words", {})
    return [word for fact, group in words.items() if fact not in GENDERS for word in group]


def _holds_word(quote: str, word: str) -> bool:
    # Tokenized, the French title "m." is "m", which any elided "m'" matches.
    if word.endswith("."):
        return re.search(rf"(?<!\w){re.escape(normalize(word))}", normalize(quote)) is not None
    return quote_names_value(quote, word)


def parse_person_verdict(
    payload: object,
    name: str,
    aliases: list[str],
    book_text: str,
    places: dict[str, str],
    lang_cfg: dict,
    species: str = "",
) -> dict:
    """This character's verified facts, from the agent's reply; ``{}`` when none holds.

    Each claim is judged alone, so one ungrounded fact never costs the others. Its
    quote must be verbatim in the book and name this character. A text fact must be
    named by its quote; a residence must be on the PLACE roster (``places``, folded
    surface -> canonical name), which is what makes it a live link. A gender's quote
    must hold a word of that gender, and an eye value a colour word. An occupation
    is not the character's kind: its ``species`` verdict, a species marker or an
    animal (STU-2252: Toto's "dog").
    """
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return {}
    if not isinstance(payload, dict):
        return {}

    fact_words = lang_cfg.get("person_fact_words", {})
    gender_words = {
        "male": [
            *fact_words.get("male", []),
            *lang_cfg.get("masculine_titles", []),
            *lang_cfg.get("masculine_ranks", []),
        ],
        "female": [
            *fact_words.get("female", []),
            *lang_cfg.get("feminine_titles", []),
            *lang_cfg.get("feminine_ranks", []),
        ],
    }

    def holds_one_of(quote: str, words: list[str]) -> bool:
        return any(_holds_word(quote, word) for word in words)

    kinds = {
        normalize(word)
        for word in [species, *lang_cfg.get("species_markers", []), *lang_cfg.get("animal_kinds", [])]
        if word
    }

    facts: dict = {}
    for fact in PERSON_FACTS:
        claim = payload.get(fact)
        if not isinstance(claim, dict):
            continue
        value = str(claim.get("value") or "").strip()
        quote = str(claim.get("quote") or "").strip()
        if not is_quoted(quote, [{"text": book_text}]):
            continue
        if not quote_names_entity(quote, name, aliases):
            continue
        if fact in _WORD_GATED and not holds_one_of(quote, fact_words.get(fact, [])):
            continue
        if fact == "gender":
            value = value.lower()
            grounded = holds_one_of(quote, gender_words.get(value, []))
        elif fact == "eyes":
            grounded = quote_names_value(quote, value) and holds_one_of(value, lang_cfg.get("eye_colours", []))
        elif fact == "occupation":
            grounded = quote_names_value(quote, value) and normalize(value) not in kinds
        elif fact == "residence":
            value = grounded_name(value, quote, places) or ""
            grounded = bool(value)
        else:
            grounded = quote_names_value(quote, value)
        if grounded:
            facts[fact] = {"value": value, "quote": quote}
    return facts
