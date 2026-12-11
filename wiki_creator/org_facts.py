"""Decide an ORG's infobox facts: where it is run from, who founded it and
whether it still exists when the book ends (STU-2192).

`place_facts`' shape: code picks the passages, one call per organization judges
them, and every claim must be grounded in a verbatim quote.

Every helper fails toward an omitted slot: all three are OPT.
"""

from __future__ import annotations

import json

from wiki_creator.canonicalize import canonical_key
from wiki_creator.entity_status import grounded_name
from wiki_creator.page_templates import chrome_label
from wiki_creator.roster import is_quoted, quote_names_entity, quote_names_value

ARTIFACT_VERSION = 1

ORG_FACTS = ("headquarters", "founder", "status")
STATUS_VALUES = ("active", "defunct")

# The lang-pack lists a quote must draw from to state each fact, and not merely
# name both ends of it: that was place-facts' whole error (STU-2240).
CUE_KEYS = {
    "headquarters": "org_headquarters_words",
    "founder": "org_founder_words",
    "defunct": "org_defunct_words",
}


def cue_words(lang_cfg: dict) -> dict[str, list[str]]:
    return {fact: list(lang_cfg.get(key) or []) for fact, key in CUE_KEYS.items()}


def parse_org_verdict(
    payload: object,
    name: str,
    aliases: list[str],
    book_text: str,
    roster: dict[str, dict[str, str]],
    cues: dict[str, list[str]],
) -> dict:
    """This organization's verified facts, from the agent's reply; ``{}`` when none holds.

    Each claim is judged alone, so one ungrounded fact never costs the others. Its
    quote must be verbatim in the book and name this organization. Headquarters
    must also be a PLACE and a founder a PERSON of the roster (type -> folded
    surface -> canonical name), named in a quote that holds one of the fact's cue
    words; a `defunct` status needs its cue word too.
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

    def says(quote: str, fact: str) -> bool:
        return any(quote_names_value(quote, word) for word in cues[fact])

    def named(claim: object, fact: str, names: dict[str, str]) -> dict | None:
        quote = grounded_quote(claim)
        if not quote or not isinstance(claim, dict) or not says(quote, fact):
            return None
        value = grounded_name(claim.get("value"), quote, names)
        if not value or canonical_key(value) in own_keys:
            return None
        return {"value": value, "quote": quote}

    own_keys = {canonical_key(surface) for surface in (name, *aliases)}
    facts: dict = {}

    headquarters = named(payload.get("headquarters"), "headquarters", roster["PLACE"])
    if headquarters:
        facts["headquarters"] = headquarters

    claims = payload.get("founder")
    founders: dict[str, dict] = {}
    for claim in claims if isinstance(claims, list) else []:
        founder = named(claim, "founder", roster["PERSON"])
        if founder:
            founders.setdefault(founder["value"], founder)
    if founders:
        facts["founder"] = list(founders.values())

    claim = payload.get("status")
    quote = grounded_quote(claim)
    value = str(claim.get("value") or "").strip().lower() if isinstance(claim, dict) else ""
    if quote and value in STATUS_VALUES and (value != "defunct" or says(quote, "defunct")):
        facts["status"] = {"value": value, "quote": quote}
    return facts


def org_status_label(status: str | None, lang: str) -> str | None:
    """The localized label, or None: unlike a character's status, an organization's
    has no fallback."""
    return chrome_label(f"org_status_{status}", lang) if status in STATUS_VALUES else None
