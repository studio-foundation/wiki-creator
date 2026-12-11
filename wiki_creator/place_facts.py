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
from collections.abc import Iterable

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
    lang: dict,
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
    toward, not to rule (STU-2246). Nor does a title in front of the person's name,
    unless this place follows it: "King Galbatorix" does not say king of what (STU-2262).
    A title in front of another PERSON's name never does (STU-2267).

    A ruler may rest on two quotes instead (STU-2263): ``quote`` says this place is
    ruled, ``person_quote`` gives the person a ruler's title.
    """
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return {}
    if not isinstance(payload, dict):
        return {}

    unmarked_book = _unmarked(book_text)

    def book_quote(claim: object, key: str) -> str | None:
        quote = str(claim.get(key) or "").strip() if isinstance(claim, dict) else ""
        return quote if is_quoted(_unmarked(quote), [{"text": unmarked_book}]) else None

    def grounded_quote(claim: object) -> str | None:
        quote = book_quote(claim, "quote")
        return quote if quote and quote_names_entity(quote, name, aliases) else None

    def ruler_claim(claim: dict) -> dict | None:
        quote = grounded_quote(claim)
        if quote:
            person = grounded_name(claim.get("value"), quote, roster["PERSON"])
            if person and (
                not lang.get("ruler_words")
                or _states_rule(quote, person, roster["PERSON"], [name, *aliases], lang)
            ):
                return {"value": person, "quote": quote}
        # The model sometimes swaps the two.
        return two_quotes(claim, "quote", "person_quote") or two_quotes(claim, "person_quote", "quote")

    def two_quotes(claim: dict, place_key: str, person_key: str) -> dict | None:
        quote, person_quote = book_quote(claim, place_key), book_quote(claim, person_key)
        titles = lang.get("ruler_titles", [])
        if not (quote and person_quote and titles and lang.get("ruler_words")):
            return None
        person = grounded_name(claim.get("value"), person_quote, roster["PERSON"])
        if not person:
            return None
        # "Orrin ruled Surda" says who rules Surda, and it is not the other quote's person.
        own, others = _surfaces(roster["PERSON"], person)
        if (
            not quote_names_entity(quote, "", sorted(_untitled(others, titles)))
            and quote_names_entity(person_quote, "", titled_surfaces(own, titles))
            and quote_names_entity(quote, name, aliases)
            and _states_rule(quote, person, roster["PERSON"], [name, *aliases], lang)
        ):
            return {"value": person, "quote": quote, "person_quote": person_quote}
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
            if not isinstance(claim, dict):
                continue
            if fact == "ruler":
                kept = ruler_claim(claim)
            else:
                quote = grounded_quote(claim) or ""
                person = grounded_name(claim.get("value"), quote, roster["PERSON"])
                kept = {"value": person, "quote": quote} if person else None
            if kept:
                people.setdefault(kept["value"], kept)
        if people:
            facts[fact] = list(people.values())
    return facts


def _unmarked(text: str) -> str:
    """``text`` less its quotation marks, which the model adds and drops freely."""
    return re.sub('["“”«»]', "", text)


def _surfaces(people: dict[str, str], person: str) -> tuple[list[str], list[str]]:
    """The person's surfaces, and everyone else's."""
    own = [s for s, owner in people.items() if owner == person]
    return own, [s for s, owner in people.items() if owner != person]


def titled_surfaces(person: list[str], titles: list[str]) -> list[str]:
    """Each ruler's title in front of each of the person's names: "queen lucy"."""
    names = sorted(_untitled(person, titles))
    return [f"{title} {name}" for title in titles for name in names]


def _untitled(person: list[str], titles: list[str]) -> set[str]:
    # "Princess Ozma" on the registry is titled too; "King" alone is not a name.
    names = {re.sub(rf"^(?:{_any(titles)} )+", "", normalize(s)) for s in person}
    return names - {normalize(t) for t in titles}


def _states_rule(
    quote: str, person: str, people: dict[str, str], place: list[str], lang: dict
) -> bool:
    """True iff a ruler word is left in ``quote`` once the ones that say nothing
    about this person and place are taken out. ``people`` maps each surface to its
    person and ``place`` is the place's surfaces."""
    titles = lang.get("ruler_titles", [])
    words = [*lang["ruler_words"], *titles]
    text = normalize(quote)
    reflexive_pronouns = lang.get("reflexive_pronouns", [])
    if reflexive_pronouns:
        text = re.sub(rf"\b{_any(reflexive_pronouns)} {_any(words)}\b", " ", text)
    if titles:
        own, others = _surfaces(people, person)
        text = _without_titles(text, own, others, place, titles, lang.get("name_connectors", []))
    return any(quote_names_value(text, w) for w in words)


def _without_titles(
    text: str,
    own: list[str],
    others: list[str],
    place: list[str],
    titles: list[str],
    connectors: list[str],
) -> str:
    """``text`` less each title in front of a person's name, keeping the
    "King Kik-a-bray of Dunkiton" that names this person and this place."""
    title_run = rf"(?:{_any(titles)} )+"
    own_names = _untitled(own, titles)
    names = own_names | _untitled(others, titles)
    if not names:
        return text
    of_place = rf"(?: {_any(connectors)})+ ?{_any(place)}(?!\w)"
    return re.sub(
        rf"\b{title_run}(?P<name>{_any(names)})(?!\w)(?:{of_place})?",
        lambda m: m[0] if m["name"] in own_names and re.search(of_place, m[0]) else " ",
        text,
    )


def _any(surfaces: Iterable[str]) -> str:
    """A regex group matching any of ``surfaces``, the longest first."""
    folded = sorted({normalize(s) for s in surfaces} - {""}, key=len, reverse=True)
    return f"(?:{'|'.join(map(re.escape, folded))})"
