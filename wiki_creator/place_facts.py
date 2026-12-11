"""Decide a PLACE's infobox facts: what kind of place it is, the country it lies
in, who rules it and who lives there (STU-784).

One question per place, not one per slot: the four facts are read off the same
passages. The shape is the entity trio's (STU-2018): code picks the passages, one
call judges them, and every claim must be grounded in a verbatim quote.

`ruler` and `residents` are asked here and not read off the relation graph, which
only types PERSON pairs and has no residence or rule type.

Every helper fails toward an omitted slot: all four are OPT. One exception: a lang
pack without ``ruler_words`` or ``country_words`` turns that gate off.
"""

from __future__ import annotations

import json
import re

from wiki_creator.canonicalize import canonical_key
from wiki_creator.entity_status import grounded_name
from wiki_creator.roster import is_quoted, normalize, quote_names_entity, quote_names_value

ARTIFACT_VERSION = 1

TEXT_FACTS = ("type", "country")
PEOPLE_FACTS = ("ruler", "residents")
PLACE_FACTS = TEXT_FACTS + PEOPLE_FACTS


def parse_place_verdict(
    payload: object,
    name: str,
    aliases: list[str],
    book_text: str,
    roster: dict[str, dict[str, str]],
    ruler_words: list[str],
    reflexive_pronouns: list[str],
) -> dict:
    """This place's verified facts, from the agent's reply; ``{}`` when none holds.

    Each claim is judged alone, so one ungrounded fact never costs the others. Its
    quote must be verbatim in the book, name this place, and name the value. A
    ruler or resident must also be a PERSON of the wiki and a country a PLACE
    (``roster``, type -> folded surface -> canonical name), which is what makes it
    a live link and keeps the Wizard Oz from passing for the Land of Oz. A ruler's
    quote must say so (``ruler_words``): "travel to the Land of the South and ask
    Glinda" names both and states nothing (STU-2240). A ruler word right after one of
    ``reflexive_pronouns`` does not say so: French "se diriger vers" is to head
    toward, not to rule (STU-2246).
    """
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return {}
    if not isinstance(payload, dict):
        return {}

    def grounded_quote(claim: object) -> str | None:
        quote = str(claim.get("quote") or "").strip() if isinstance(claim, dict) else ""
        if is_quoted(quote, [{"text": book_text}]) and quote_names_entity(quote, name, aliases):
            return quote
        return None

    own_keys = {canonical_key(surface) for surface in (name, *aliases)}
    facts: dict = {}
    for fact in TEXT_FACTS:
        claim = payload.get(fact)
        quote = grounded_quote(claim)
        value = str(claim.get("value") or "").strip() if isinstance(claim, dict) else ""
        if not quote or not quote_names_value(quote, value):
            continue
        if fact == "country":
            country = grounded_name(value, quote, roster["PLACE"])
            # A kingdom is not in itself.
            if not country or canonical_key(country) in own_keys:
                continue
            value = country
        facts[fact] = {"value": value, "quote": quote}

    for fact in PEOPLE_FACTS:
        claims = payload.get(fact)
        people: dict[str, dict] = {}
        for claim in claims if isinstance(claims, list) else []:
            quote = grounded_quote(claim)
            if not quote:
                continue
            person = grounded_name(claim.get("value"), quote, roster["PERSON"])
            unstated = fact == "ruler" and ruler_words and not _states_rule(
                quote, ruler_words, reflexive_pronouns
            )
            if person and not unstated:
                people.setdefault(person, {"value": person, "quote": quote})
        if people:
            facts[fact] = list(people.values())
    return facts


def _states_rule(quote: str, ruler_words: list[str], reflexive_pronouns: list[str]) -> bool:
    text = normalize(quote)
    if reflexive_pronouns:
        pronouns, words = (
            "|".join(re.escape(normalize(w)) for w in group)
            for group in (reflexive_pronouns, ruler_words)
        )
        text = re.sub(rf"\b(?:{pronouns}) (?:{words})\b", " ", text)
    return any(quote_names_value(text, w) for w in ruler_words)
