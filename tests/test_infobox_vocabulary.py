"""The infobox template and the page renderer share one vocabulary (STU-729).

The bug this guards: the hand-kept ``infobox_source`` declared ``{{{name}}}`` /
``{{{first_seen}}}`` while the renderer emitted ``nom`` / ``apparition``, so every
infobox row — including the character-name header — rendered empty. The template is
now generated from the declared infobox tokens, and every renderer must emit only
those tokens.
"""
import re

import pytest

import scripts.generate_wiki_pages as gwp
from wiki_creator.entity_taxonomy import declared_types
from wiki_creator.event_pages import event_infobox_fields
from wiki_creator.infobox_relationships import INFOBOX_BUCKET_TOKENS
from wiki_creator.page_templates import infobox_tokens, render_infobox_source, resolve_template
from wiki_creator.person_facts import PERSON_FACTS
from wiki_creator.place_facts import PEOPLE_FACTS, PLACE_FACTS

_PARAM_RE = re.compile(r"\{\{\{(\w+)")


def _params(source: str) -> set[str]:
    return set(_PARAM_RE.findall(source))


@pytest.mark.parametrize("lang", ["fr", "en"])
@pytest.mark.parametrize("etype", declared_types())
def test_generated_template_declares_exactly_the_declared_tokens(etype, lang):
    tokens = infobox_tokens(etype)
    source = render_infobox_source(etype, lang)
    if not tokens:
        assert source is None
        return
    # The header carries the name token, the rest are labelled rows — together the
    # template's parameters are exactly the declared token set, in both languages.
    assert _params(source) == set(tokens)
    assert source.startswith('<includeonly>\n{| class="infobox"\n|-\n! colspan="2" | {{{' + tokens[0] + "}}}")


# STU-730: an English wiki must not ship French infobox row labels. Kept from the
# hand-kept-rows implementation STU-729 replaced — the localization it asserts is
# now a property of the generated template, and must stay one.
_FRENCH_LABELS = [
    "Aussi connu comme", "Titre(s)", "Statut", "Décès", "Espèce/Race", "Espèce",
    "Résidence", "Première apparition", "Première mention", "Amours",
    "Amis et alliés", "Ennemis", "Localisation", "Membres notables", "Siège",
    "Chapitre", "Événement", "Alias", "Titres", "Apparition", "Famille",
]


def test_infobox_labels_localized_to_english():
    for etype in ("PERSON", "PLACE", "ORG", "EVENT", "FACTION"):
        content = render_infobox_source(etype, "en")
        for french in _FRENCH_LABELS:
            assert f"'''{french}'''" not in content, f"{etype}: French label {french!r} in en template"
    person = render_infobox_source("PERSON", "en")
    assert "'''Aliases'''" in person
    assert "'''Species'''" in person
    assert "'''Appearance'''" in person


def test_infobox_labels_follow_output_language():
    fr = render_infobox_source("PERSON", "fr")
    en = render_infobox_source("PERSON", "en")
    assert "'''Décès'''" in fr and "'''Death'''" in en
    # Parameter names are language-independent — only the labels move.
    assert "{{{death|}}}" in fr and "{{{death|}}}" in en


def test_relationship_buckets_are_person_tokens():
    # The Family/Romance/Friends/Enemies infobox rows are built independently of the
    # template — they must stay a subset of what PERSON declares.
    assert set(INFOBOX_BUCKET_TOKENS) <= set(infobox_tokens("PERSON"))


def test_event_builder_emits_only_event_tokens():
    event = {
        "description": "the duel",
        "participants": ["Cain", "Celaena"],
        "places": ["Rifthold"],
        "chapter": 48,
        "outcome": "Celaena wins",
    }
    # `nom` is added by generate_event_pages alongside the deterministic event facts.
    emitted = {"nom", *event_infobox_fields(event).keys()}
    assert emitted <= set(infobox_tokens("EVENT"))


def test_binder_drops_writer_leaked_keys_for_a_location():
    # The Oz symptom in miniature: a location writer emits `name`/`place_type`/`region`
    # (no matching template parameter). After binding, only declared PLACE tokens
    # survive, so nothing renders into a row the template never declares.
    entity = {"canonical_name": "Emerald City", "type": "PLACE",
              "importance": "principal", "books": ["01-oz"]}
    page = {"infobox_fields": {"name": "Emerald City", "place_type": "City", "region": "Oz"}}
    gwp._bind_batch_fields(page, entity, {"generation": {"output_language": "en"}})
    assert set(page["infobox_fields"]) <= set(infobox_tokens("PLACE"))
    assert page["infobox_fields"]["nom"] == "Emerald City"
    assert "name" not in page["infobox_fields"]
    assert "place_type" not in page["infobox_fields"]
    assert "region" not in page["infobox_fields"]


# STU-2235: `_bind_batch_fields` clears an extracted-fact slot the pipeline leaves
# empty, so a declared slot nothing computes is a template row that never fills.
_EVERY_FACT = {
    "titles": ["Captain"],
    "status": "alive",
    "affiliation": "the Guild",
    "members": ["Ann"],
    "species": "elf",
    "person_facts": {f: "female" if f == "gender" else "x" for f in PERSON_FACTS},
    "place_facts": {f: ["Ann"] if f in PEOPLE_FACTS else "x" for f in PLACE_FACTS},
    "org_facts": {"headquarters": "Rifthold", "founder": ["Ann"], "status": "active"},
    "death_agent": "Bob",
    "death_place": "Rifthold",
}
_EVERY_EVENT_FACT = {"participants": ["Ann"], "places": ["Rifthold"], "chapter": 3, "outcome": "won"}


@pytest.mark.parametrize("etype", declared_types())
def test_every_extracted_fact_infobox_token_is_computed(etype):
    entity = {"type": etype, **_EVERY_FACT}
    computed = set(INFOBOX_BUCKET_TOKENS) | set(event_infobox_fields(_EVERY_EVENT_FACT))
    uncomputed = [
        slot.token for slot in resolve_template(etype, "principal").infobox()
        if slot.provenance == "extracted-fact"
        and slot.token not in computed
        and not gwp._extracted_fact_value(entity, slot.token, lang="en")
    ]
    assert uncomputed == []
