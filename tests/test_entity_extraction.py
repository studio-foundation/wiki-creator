"""Tests for scripts/entity_extraction.py — spaCy NER stage."""
import pytest
import spacy
from spacy.tokens import Span
import sys
import os

from scripts.entity_extraction import (
    extract_entities, extract_context, split_entities, split_by_type,
    KEPT_LABELS, LABEL_TO_TYPE, _is_valid_mention, _truncate_mention,
    _get_min_mentions_absolute, filter_entities_by_min_mentions,
    _retag_entity_type_from_context,
    _resolve_cue_words_language, _load_cue_words,
    _audit_ner_labels,
    _is_valid_span, _warn_if_no_pos_tagger,
    _extend_leading_honorific, _retype_demonym, _attribute_bare_ranks,
)
from wiki_creator.chapters import is_frontmatter_chapter as _is_frontmatter_chapter


from _markers import requires_en_sm, requires_fr_lg


@pytest.fixture(scope="module")
def nlp():
    """Small English model for fast tests."""
    from _markers import spacy_model_available
    if not spacy_model_available("en_core_web_sm"):
        pytest.skip("requires spaCy model en_core_web_sm")
    return spacy.load("en_core_web_sm")


def test_extracts_person_entity(nlp):
    """A clearly named person should appear in the registry."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Harry Potter lived at number four, Privet Drive. He was a wizard."}
    ]
    result = extract_entities(chapters, nlp)
    all_mentions = [
        m
        for entry in result["entities"].values()
        for m in entry["raw_mentions"]
    ]
    assert any("Harry" in m or "Potter" in m for m in all_mentions), (
        f"Expected a Harry/Potter mention, got: {all_mentions}"
    )


def test_filters_irrelevant_types(nlp):
    """DATE and CARDINAL entities should be excluded."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "It was January 1st, 2024. There were 42 chairs."}
    ]
    result = extract_entities(chapters, nlp)
    assert result["entities"] == {}, (
        f"Expected empty registry, got: {result['entities']}"
    )


def test_accumulates_cross_chapter(nlp):
    """Same surface form in two chapters → one registry entry with both chapters."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into the room and greeted everyone."},
        {"id": "ch02", "title": "Chapter 2", "content": "Alice sat down quietly by the window."},
    ]
    result = extract_entities(chapters, nlp)
    alice_entries = [
        entry for entry in result["entities"].values()
        if any("alice" in m.lower() for m in entry["raw_mentions"])
    ]
    assert len(alice_entries) == 1, f"Expected 1 Alice entry, got {len(alice_entries)}"
    entry = alice_entries[0]
    assert "ch01" in entry["mentions_by_chapter"], "ch01 should be in mentions_by_chapter"
    assert "ch02" in entry["mentions_by_chapter"], "ch02 should be in mentions_by_chapter"


def test_context_does_not_exceed_3_sentences(nlp):
    """Context extracted around an entity should be at most ~3 sentences."""
    content = (
        "The wind blew hard across the moor. "
        "Alice entered the grand hall and looked around. "
        "She noticed the paintings on the wall. "
        "The flames in the fireplace danced wildly. "
        "Nobody spoke a single word."
    )
    chapters = [{"id": "ch01", "title": "Chapter 1", "content": content}]
    result = extract_entities(chapters, nlp)
    for entry in result["entities"].values():
        for contexts in entry["mentions_by_chapter"].values():
            for ctx in contexts:
                approx_sentences = ctx.count(". ") + ctx.count("! ") + ctx.count("? ") + 1
                assert approx_sentences <= 4, (
                    f"Context has too many sentences ({approx_sentences}): {ctx!r}"
                )


def test_no_raw_chapter_content_in_registry(nlp):
    """No registry value should equal the full chapter content."""
    content = (
        "Sherlock Holmes walked down Baker Street in the fog. "
        "He turned his collar up against the chill. "
        "Watson followed close behind."
    )
    chapters = [{"id": "ch01", "title": "Chapter 1", "content": content}]
    result = extract_entities(chapters, nlp)
    for entry in result["entities"].values():
        for contexts in entry["mentions_by_chapter"].values():
            for ctx in contexts:
                assert ctx != content, (
                    f"Context must not be the full chapter text. Got: {ctx!r}"
                )


def test_entity_ids_are_sequential(nlp):
    """Entity IDs should be entity_001, entity_002, etc."""
    chapters = [
        {
            "id": "ch01",
            "title": "Chapter 1",
            "content": "Elizabeth Bennet met Mr. Darcy at the ball in London.",
        }
    ]
    result = extract_entities(chapters, nlp)
    ids = sorted(result["entities"].keys())
    for i, entity_id in enumerate(ids, start=1):
        assert entity_id == f"entity_{i:03d}", f"Expected entity_{i:03d}, got {entity_id}"


def test_first_seen_is_correct(nlp):
    """first_seen should be the chapter ID where the entity first appears."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Sherlock Holmes visited London on a grey morning."},
        {"id": "ch02", "title": "Chapter 2", "content": "Sherlock Holmes walked through London again the next day."},
    ]
    result = extract_entities(chapters, nlp)
    london_entries = [
        entry for entry in result["entities"].values()
        if any("london" in m.lower() for m in entry["raw_mentions"])
    ]
    assert len(london_entries) >= 1, "London should be recognized as a GPE entity"
    assert london_entries[0]["first_seen"] == "ch01"


def test_entity_type_is_included(nlp):
    """Each entity entry should have a type field."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London."}
    ]
    result = extract_entities(chapters, nlp)
    for entry in result["entities"].values():
        assert "type" in entry, f"Missing 'type' field in entry: {entry}"
        assert entry["type"] in {"PERSON", "PLACE", "ORG", "EVENT", "OTHER"}


def test_place_cues_no_longer_retag_person_to_place():
    entity = {
        "type": "PERSON",
        "raw_mentions": ["Endovier"],
        "mentions_by_chapter": {
            "ch01": [
                "Celaena was imprisoned in Endovier for one year.",
                "Endovier was a brutal labor camp in Adarlan.",
            ]
        },
    }
    assert _retag_entity_type_from_context(entity) == "PERSON"


def test_retags_event_from_context():
    entity = {
        "type": "PERSON",
        "raw_mentions": ["Yulemas"],
        "mentions_by_chapter": {
            "ch01": [
                "The court announced the Yulemas ball at dusk.",
                "She woke on Yulemas morning to church bells.",
            ]
        },
    }
    assert _retag_entity_type_from_context(entity) == "EVENT"


@pytest.mark.parametrize(
    ("name", "source_type", "contexts"),
    [
        (
            "Dorian",
            "ORG",
            ["Prince Dorian said nothing and looked away."],
        ),
        (
            "Nehemia",
            "ORG",
            ["Princess Nehemia asked Celaena to train with her."],
        ),
        (
            "Cain",
            "ORG",
            ["Cain said he would win the duel."],
        ),
        (
            "Kaltain",
            "PLACE",
            ["Lady Kaltain smiled and walked toward the prince."],
        ),
    ],
)
def test_retags_org_or_place_to_person_from_context(name, source_type, contexts):
    entity = {
        "type": source_type,
        "raw_mentions": [name],
        "mentions_by_chapter": {"ch01": contexts},
    }
    assert _retag_entity_type_from_context(entity) == "PERSON"


@pytest.mark.parametrize(
    ("name", "context"),
    [
        ("Gaultière", "— Oui, reprenait la Gaultière, elle avait un chapeau."),
        ("Gringoire", "— Mais non, dit Gringoire."),
    ],
)
def test_retags_place_to_person_from_inverted_french_speech_verb(name, context):
    """STU-2353: a French dialogue tag puts the verb before the name, an article optional."""
    entity = {"type": "PLACE", "raw_mentions": [name], "mentions_by_chapter": {"ch01": [context]}}
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("fr")) == "PERSON"


def test_english_speech_verb_before_mention_is_no_cue():
    entity = {"type": "ORG", "raw_mentions": ["Dorian"], "mentions_by_chapter": {"ch01": ["Nobody said Dorian."]}}
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("en")) == "ORG"


@pytest.mark.parametrize("context", ["Dorian's sword was drawn.", "Dorian’s sword was drawn."])
def test_retags_org_to_person_from_english_possessive(context):
    entity = {"type": "ORG", "raw_mentions": ["Dorian"], "mentions_by_chapter": {"ch01": [context]}}
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("en")) == "PERSON"


def test_french_declares_no_possessive_cue():
    """STU-2355: the English possessive is not a person cue in a French book."""
    entity = {"type": "PLACE", "raw_mentions": ["Rouen"], "mentions_by_chapter": {"ch01": ["Rouen's"]}}
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("fr")) == "PLACE"


class _OrgTypingNlp:
    """Types every entity ORG, the way spaCy types a name it never memorised."""

    def __init__(self, nlp):
        self._nlp = nlp

    def __call__(self, text):
        doc = self._nlp(text)
        doc.ents = [Span(doc, e.start, e.end, label="ORG") for e in doc.ents]
        return doc


def test_context_retag_repairs_an_org_typed_person(nlp):
    chapters = [{"id": "ch01", "content": "Dorian said nothing and looked away."}]
    result = extract_entities(chapters, _OrgTypingNlp(nlp))
    assert [e["type"] for e in result["entities"].values()] == ["PERSON"]


def test_context_retag_is_skipped_when_the_model_types_by_prompt(nlp):
    """STU-537: the retag repairs spaCy's typing of names it never memorised.

    Under `invented_names` GLiNER types by prompt, so an unseen name costs it
    nothing and the repair only did harm — it retyped Eragon's `Empire` from ORG
    to PERSON. Measured against the oracle roster, not assumed: 84/103 without
    it, 83/103 with.
    """
    chapters = [{"id": "ch01", "content": "Dorian said nothing and looked away."}]
    result = extract_entities(chapters, _OrgTypingNlp(nlp), retag_from_context=False)
    assert [e["type"] for e in result["entities"].values()] == ["ORG"]


def test_resolve_cue_words_language_auto_uses_book_language():
    # "auto"/None fall back to the resolved book language, not model-name inference.
    assert _resolve_cue_words_language("fr", "auto") == "fr"
    assert _resolve_cue_words_language("en", None) == "en"


def test_resolve_cue_words_language_explicit_override_wins():
    assert _resolve_cue_words_language("fr", "en") == "en"
    assert _resolve_cue_words_language("en", "all") == "all"


def test_resolve_cue_words_language_invalid_falls_back_to_book_language():
    assert _resolve_cue_words_language("fr", "klingon") == "fr"


def test_load_cue_words_all_merges_languages():
    cues = _load_cue_words("all")
    assert "in" in cues["place_prepositions"]      # EN
    assert "dans" in cues["place_prepositions"]    # FR


def test_resolve_cue_words_language_accepts_es():
    assert _resolve_cue_words_language("es", None) == "es"
    assert _resolve_cue_words_language("fr", "es") == "es"


def test_load_cue_words_es_loads_spanish_pack():
    # A Spanish book must extract with Spanish cue-words, not the English fallback (STU-452).
    cues = _load_cue_words("es")
    assert "ciudad" in cues["place_cue_words"]
    assert "señor" in cues["person_cue_words"]
    assert "en" in cues["place_prepositions"]
    assert "city" not in cues["place_cue_words"]  # not falling back to en.json


# --- split_entities tests ---

def test_split_entities_for_resolution_has_no_mentions_by_chapter(nlp):
    """entities_for_resolution must not include mentions_by_chapter."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London."}
    ]
    result = extract_entities(chapters, nlp)
    entities_for_resolution, _ = split_entities(result["entities"])
    for entry in entities_for_resolution.values():
        assert "mentions_by_chapter" not in entry, (
            f"entities_for_resolution must not contain mentions_by_chapter: {entry}"
        )


def test_split_entities_full_has_mentions_by_chapter(nlp):
    """entities_full must include mentions_by_chapter."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London."}
    ]
    result = extract_entities(chapters, nlp)
    _, entities_full = split_entities(result["entities"])
    for entry in entities_full.values():
        assert "mentions_by_chapter" in entry, (
            f"entities_full must contain mentions_by_chapter: {entry}"
        )


def test_split_entities_same_keys(nlp):
    """Both split outputs must have the same entity IDs."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Sherlock Holmes visited Watson in London."}
    ]
    result = extract_entities(chapters, nlp)
    entities_for_resolution, entities_full = split_entities(result["entities"])
    assert set(entities_for_resolution.keys()) == set(entities_full.keys())


def test_split_entities_for_resolution_has_core_fields(nlp):
    """entities_for_resolution entries must have type, raw_mentions, and first_seen."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Elizabeth Bennet met Mr. Darcy in London."}
    ]
    result = extract_entities(chapters, nlp)
    entities_for_resolution, _ = split_entities(result["entities"])
    for entity_id, entry in entities_for_resolution.items():
        assert "type" in entry, f"[{entity_id}] missing 'type'"
        assert "raw_mentions" in entry, f"[{entity_id}] missing 'raw_mentions'"
        assert "first_seen" in entry, f"[{entity_id}] missing 'first_seen'"


# --- mention_spans_by_chapter tests (STU-489) ---

def test_mention_spans_offsets_slice_back_to_surface(nlp):
    """Every persisted span must slice the chapter content back to its surface."""
    chapters = [
        {
            "id": "ch01",
            "title": "Chapter 1",
            "content": (
                "Alice walked into the room. Everyone greeted Alice warmly. "
                "Later, Alice sat by the window while Bob watched."
            ),
        }
    ]
    result = extract_entities(chapters, nlp)
    content = chapters[0]["content"]
    checked = 0
    for entry in result["entities"].values():
        assert "mention_spans_by_chapter" in entry
        for chapter_id, spans in entry["mention_spans_by_chapter"].items():
            assert chapter_id == "ch01"
            for span in spans:
                assert content[span["start"]:span["end"]] == span["surface"]
                checked += 1
    assert checked > 0, f"no spans recorded: {result['entities']}"


def test_mention_spans_not_capped_unlike_contexts(nlp):
    """Contexts are capped at 3 per chapter; spans record every occurrence."""
    content = " ".join(f"Alice looked at sentence number {i}." for i in range(5))
    chapters = [{"id": "ch01", "title": "Chapter 1", "content": content}]
    result = extract_entities(chapters, nlp)
    alice = next(
        entry for entry in result["entities"].values()
        if "Alice" in entry["raw_mentions"]
    )
    contexts = alice["mentions_by_chapter"]["ch01"]
    spans = alice["mention_spans_by_chapter"]["ch01"]
    assert len(contexts) == 3
    assert len(spans) == alice["mention_count"] == 5
    # Contexts pair with the first spans (both appended in occurrence order).
    for span, context in zip(spans, contexts):
        assert span["surface"] in context


def test_split_entities_for_resolution_has_no_mention_spans(nlp):
    """entities_for_resolution stays lightweight: spans live only in entities_full."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London."}
    ]
    result = extract_entities(chapters, nlp)
    entities_for_resolution, entities_full = split_entities(result["entities"])
    for entry in entities_for_resolution.values():
        assert "mention_spans_by_chapter" not in entry
    for entry in entities_full.values():
        assert "mention_spans_by_chapter" in entry


# --- --test mode integration test ---

@requires_en_sm
def test_test_mode_exits_successfully():
    """python scripts/entity_extraction.py --test should exit 0 and print a summary."""
    import subprocess
    result = subprocess.run(
        [sys.executable, "scripts/entity_extraction.py", "--test"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, f"--test mode failed:\nstdout={result.stdout}\nstderr={result.stderr}"
    assert "Total entities extracted:" in result.stdout, (
        f"Expected entity count in output. Got:\n{result.stdout}"
    )
    assert "Sample (first 3 entities" in result.stdout, (
        f"Expected entity sample in output. Got:\n{result.stdout}"
    )

# --- _is_valid_mention filter tests ---


def test_is_valid_mention_rejects_too_short():
    assert _is_valid_mention("E") is False
    assert _is_valid_mention("Me") is False
    assert _is_valid_mention("II") is False
    assert _is_valid_mention("Ah") is False
    assert _is_valid_mention("Or") is False


def test_is_valid_mention_rejects_lowercase_start():
    assert _is_valid_mention("objectai") is False
    assert _is_valid_mention("plaidais-je") is False


def test_is_valid_mention_rejects_non_alpha_start():
    """Dash-prefixed dialog fragments like '— Liberté' must be rejected."""
    assert _is_valid_mention("— Liberté") is False
    assert _is_valid_mention("  ") is False


def test_is_valid_mention_accepts_valid_names():
    assert _is_valid_mention("David Martín") is True
    assert _is_valid_mention("Barcelone") is True
    assert _is_valid_mention("Sainte-Croix") is True
    assert _is_valid_mention("Balthazar") is True
    assert _is_valid_mention("Don Basilio") is True


# --- Frontmatter chapter skip tests ---


def test_skips_tagged_frontmatter_chapter(nlp):
    """Entities from a section the filter tagged must not appear in the registry."""
    chapters = [
        {"id": "Titlepage.xhtml", "title": "Title Page", "frontmatter": True,
         "content": "Harry Potter is a renowned wizard from England."},
        {"id": "ch01", "title": "Chapter 1",
         "content": "Harry Potter walked through London on a cold morning."},
    ]
    result = extract_entities(chapters, nlp)
    for entry in result["entities"].values():
        assert "Titlepage.xhtml" not in entry["mentions_by_chapter"], (
            f"Frontmatter chapter leaked into registry: {entry}"
        )


def test_tagged_chapter_yields_no_entities(nlp):
    chapters = [
        {"id": "cover.xhtml", "title": "Cover", "frontmatter": True,
         "content": "Alice Liddell discovered a magical land called Wonderland."},
    ]
    result = extract_entities(chapters, nlp)
    assert result["entities"] == {}, (
        f"Tagged chapter should produce no entities, got: {result['entities']}"
    )


def test_untagged_chapter_not_skipped(nlp):
    """A section the filter did not tag is narrative, whatever its id looks like.

    `cover.xhtml` used to be skipped on its id alone — the mechanism this replaces.
    """
    chapters = [
        {"id": "cover.xhtml", "title": "Cover",
         "content": "Alice walked into London and met Harry Potter."},
    ]
    result = extract_entities(chapters, nlp)
    assert result["entities"] != {}, "Untagged chapter should not be skipped"


# --- split_by_type tests ---

def test_split_by_type_separates_by_type(nlp):
    """split_by_type must return separate dicts for PERSON, PLACE, ORG, EVENT."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London and met the Royal Society."}
    ]
    result = extract_entities(chapters, nlp)
    _, entities_full = split_entities(result["entities"])
    by_type = split_by_type(entities_full)

    assert "PERSON" in by_type
    assert "PLACE" in by_type
    assert "ORG" in by_type
    assert "EVENT" in by_type


def test_split_by_type_entities_are_in_correct_bucket(nlp):
    """Every entity in a bucket must have the matching type."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London and met the Royal Society."}
    ]
    result = extract_entities(chapters, nlp)
    _, entities_full = split_entities(result["entities"])
    by_type = split_by_type(entities_full)

    for type_key in ("PERSON", "PLACE", "ORG", "EVENT"):
        for entity_id, entity in by_type[type_key].items():
            assert entity["type"] == type_key, (
                f"[{entity_id}] is in bucket {type_key!r} but has type={entity['type']!r}"
            )


def test_split_by_type_covers_all_entities(nlp):
    """All entities from entities_full must appear in exactly one bucket (no drops, no duplicates)."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London and met the Royal Society."}
    ]
    result = extract_entities(chapters, nlp)
    _, entities_full = split_entities(result["entities"])
    by_type = split_by_type(entities_full)

    all_bucket_ids: set[str] = set()
    total_count = 0
    for bucket in by_type.values():
        all_bucket_ids |= set(bucket.keys())
        total_count += len(bucket)

    known_types = {e["type"] for e in entities_full.values()} & {"PERSON", "PLACE", "ORG", "EVENT"}
    expected_ids = {
        eid for eid, e in entities_full.items() if e["type"] in known_types
    }
    assert all_bucket_ids == expected_ids, f"Bucket IDs don't match expected: {all_bucket_ids ^ expected_ids}"
    assert total_count == len(expected_ids), (
        f"Duplicate entities across buckets: total_count={total_count} but expected {len(expected_ids)} unique entities"
    )


def test_split_by_type_entities_retain_mentions_by_chapter(nlp):
    """Entities in each bucket must still have mentions_by_chapter."""
    chapters = [
        {"id": "ch01", "title": "Chapter 1", "content": "Alice walked into London."}
    ]
    result = extract_entities(chapters, nlp)
    _, entities_full = split_entities(result["entities"])
    by_type = split_by_type(entities_full)

    assert any(len(b) > 0 for b in by_type.values()), (
        "Expected at least one entity to be classified into a bucket"
    )
    for bucket in by_type.values():
        for entity_id, entity in bucket.items():
            assert "mentions_by_chapter" in entity, (
                f"[{entity_id}] missing mentions_by_chapter in split_by_type output"
            )


# --- FALSE_POSITIVE_WORDS / stoplist tests ---


def test_false_positive_words_is_frozenset():
    """FALSE_POSITIVE_WORDS doit être un frozenset exportable."""
    from scripts.entity_extraction import FALSE_POSITIVE_WORDS  # fails until Task 2 is implemented
    assert isinstance(FALSE_POSITIVE_WORDS, frozenset)
    assert len(FALSE_POSITIVE_WORDS) > 0


def test_is_valid_mention_rejects_stoplist_words():
    """Les mots de la stoplist, seuls, doivent être rejetés."""
    from scripts.entity_extraction import FALSE_POSITIVE_WORDS  # noqa: F401 — ensures symbol exists
    assert _is_valid_mention("Cher") is False
    assert _is_valid_mention("Chère") is False
    assert _is_valid_mention("Monsieur") is False
    assert _is_valid_mention("Madame") is False
    assert _is_valid_mention("Bonjour") is False
    assert _is_valid_mention("Merci") is False
    assert _is_valid_mention("Adieu") is False


def test_is_valid_mention_rejects_common_nouns_typed_person():
    """STU-2346: fr_core_news_lg types God and the third estate PER in Notre-Dame."""
    assert _is_valid_mention("Seigneur") is False
    assert _is_valid_mention("Marchandise") is False
    assert _is_valid_mention("Seigneur Jean") is True


def test_is_valid_mention_rejects_bare_forms_of_address():
    """STU-2349: Notre-Dame addresses the king, prelates and crowds by title alone."""
    for word in ("Monseigneur", "Sire", "Messieurs", "Éminence"):
        assert _is_valid_mention(word) is False
    assert _is_valid_mention("Sire de Beaujeu") is True


def test_is_valid_mention_rejects_possessive_forms_of_address():
    """STU-2352: Notre-Dame speaks of the cardinal as "Son Éminence"."""
    for text in ("Son Éminence", "Votre Monseigneur", "Notre Seigneur"):
        assert _is_valid_mention(text) is False
    assert _is_valid_mention("Sire de Beaujeu") is True


def test_is_valid_mention_allows_multiword_with_stoplist_root():
    """Les entités multi-mots contenant un mot de la stoplist doivent passer."""
    from scripts.entity_extraction import FALSE_POSITIVE_WORDS  # noqa: F401 — ensures symbol exists
    assert _is_valid_mention("Le Cher") is True
    assert _is_valid_mention("Monsieur Lefebvre") is True
    assert _is_valid_mention("Département du Cher") is True


def test_is_valid_mention_case_insensitive_check():
    """Le check stoplist doit être insensible à la casse."""
    from scripts.entity_extraction import FALSE_POSITIVE_WORDS  # noqa: F401 — ensures symbol exists
    assert _is_valid_mention("CHER") is False
    assert _is_valid_mention("bonjour") is False


def test_is_valid_mention_rejects_collapsed_first_person_artifacts():
    assert _is_valid_mention("Isuppose") is False
    assert _is_valid_mention("Iknew") is False
    assert _is_valid_mention("Iwin") is False
    assert _is_valid_mention("Isee") is False
    assert _is_valid_mention("Iwould") is False
    assert _is_valid_mention("Ilike") is False


def test_is_valid_mention_rejects_coordinated_duo_mentions():
    assert _is_valid_mention("Celaena and Chaol") is False
    assert _is_valid_mention("Celaena et Chaol") is False


# --- _truncate_mention tests ---


def test_truncate_mention_drops_trailing_lowercase_tokens(nlp):
    """Trailing lowercase tokens are dropped."""
    doc = nlp("She visited New York city streets yesterday.")
    start = next(i for i, t in enumerate(doc) if t.text == "New")
    # Find "city" as the last token to include (non-proper)
    york_idx = next(i for i, t in enumerate(doc) if t.text == "York")
    city_idx = york_idx + 1  # "city"
    span = doc[start:city_idx + 1]  # "New York city"
    result = _truncate_mention(span)
    assert "city" not in result, f"Expected 'city' to be dropped, got {result!r}"
    assert "New" in result, f"Expected 'New' to be in result, got {result!r}"


def test_truncate_mention_keeps_multiword_proper_noun(nlp):
    """Un nom propre multi-mots sans queue est retourné intact."""
    doc = nlp("I met Victor Hugo yesterday.")
    start = next(i for i, t in enumerate(doc) if t.text == "Victor")
    end = next(i for i, t in enumerate(doc) if t.text == "Hugo") + 1
    span = doc[start:end]
    result = _truncate_mention(span)
    assert result == "Victor Hugo", f"Expected 'Victor Hugo', got {result!r}"


def test_truncate_mention_single_token(nlp):
    """Un span d'un seul token propre est retourné tel quel."""
    doc = nlp("Alice smiled.")
    span = doc[0:1]  # "Alice"
    result = _truncate_mention(span)
    assert result == "Alice", f"Expected 'Alice', got {result!r}"


def test_truncate_mention_keeps_hyphenated_lowercase_suffix(nlp):
    """A hyphen-attached suffix (Cotton-tail) is kept even though it's lowercase (STU-767)."""
    doc = nlp("Flopsy, Mopsy, and Cotton-tail, who were good little bunnies, went down the lane.")
    start = next(i for i, t in enumerate(doc) if t.text == "Cotton")
    tail_idx = next(i for i, t in enumerate(doc) if t.text == "tail" and i > start)
    span = doc[start:tail_idx + 1]  # "Cotton-tail"
    result = _truncate_mention(span)
    assert result == "Cotton-tail", f"Expected 'Cotton-tail', got {result!r}"


@pytest.mark.parametrize("sentence, span_text, expected", [
    ("Queen Riadne's sword was sharp.", "Queen Riadne's", "Queen Riadne"),
    ("He saw Arlo Jarsdel\u2019s face.", "Arlo Jarsdel\u2019s", "Arlo Jarsdel"),
    ("They rested at Hero's Rest tonight.", "Hero's Rest", "Hero's Rest"),
])
def test_truncate_mention_drops_trailing_possessive_only(nlp, sentence, span_text, expected):
    """A final possessive is no part of the name; one inside it is (STU-2301)."""
    doc = nlp(sentence)
    start = sentence.index(span_text)
    span = doc.char_span(start, start + len(span_text))
    assert _truncate_mention(span) == expected


def test_truncate_mention_drops_trailing_word_after_hyphenated_name(nlp):
    """A genuine trailing word after a hyphen compound is still dropped."""
    doc = nlp("Cotton-tail replied quickly.")
    span = doc[0:4]  # "Cotton", "-", "tail", "replied"
    result = _truncate_mention(span)
    assert result == "Cotton-tail", f"Expected 'Cotton-tail', got {result!r}"


def test_truncate_mention_all_lowercase_returns_full(nlp):
    """Si aucun token n'est title/PROPN, retourner le span complet (cas dégénéré)."""
    doc = nlp("the quick brown fox.")
    span = doc[0:4]
    result = _truncate_mention(span)
    # Pas de token propre → retourne tout (comportement de fallback)
    assert result == span.text


# --- _extend_leading_honorific tests (STU-777) ---


def test_extend_leading_honorific_reattaches_mrs(nlp):
    """A PERSON span missing a leading 'Mrs.' is extended to include it."""
    doc = nlp("Old Mrs. Rabbit went out.")
    rabbit_idx = next(i for i, t in enumerate(doc) if t.text == "Rabbit")
    span = Span(doc, rabbit_idx, rabbit_idx + 1, label="PERSON")
    cue_words = _load_cue_words("en")
    result = _extend_leading_honorific(span, cue_words)
    assert result.text == "Mrs. Rabbit", f"Expected 'Mrs. Rabbit', got {result.text!r}"
    assert result.label_ == "PERSON"


def test_extend_leading_honorific_noop_when_not_person(nlp):
    """A non-PERSON span is left untouched even next to an honorific."""
    doc = nlp("Old Mrs. Rabbit went out.")
    rabbit_idx = next(i for i, t in enumerate(doc) if t.text == "Rabbit")
    span = Span(doc, rabbit_idx, rabbit_idx + 1, label="ORG")
    cue_words = _load_cue_words("en")
    result = _extend_leading_honorific(span, cue_words)
    assert result.text == "Rabbit"


def test_extend_leading_honorific_noop_without_adjacent_cue(nlp):
    """A preceding non-honorific token never extends the span."""
    doc = nlp("The old Rabbit went out.")
    rabbit_idx = next(i for i, t in enumerate(doc) if t.text == "Rabbit")
    span = Span(doc, rabbit_idx, rabbit_idx + 1, label="PERSON")
    cue_words = _load_cue_words("en")
    result = _extend_leading_honorific(span, cue_words)
    assert result.text == "Rabbit"


def test_extend_leading_honorific_noop_at_sentence_start(nlp):
    """A span starting at token 0 has no preceding token to check."""
    doc = nlp("Rabbit went out.")
    span = Span(doc, 0, 1, label="PERSON")
    cue_words = _load_cue_words("en")
    result = _extend_leading_honorific(span, cue_words)
    assert result.text == "Rabbit"


def test_extend_leading_honorific_noop_without_cue_words(nlp):
    """No cue_words vocabulary means no extension, not a crash."""
    doc = nlp("Old Mrs. Rabbit went out.")
    rabbit_idx = next(i for i, t in enumerate(doc) if t.text == "Rabbit")
    span = Span(doc, rabbit_idx, rabbit_idx + 1, label="PERSON")
    result = _extend_leading_honorific(span, None)
    assert result.text == "Rabbit"


def test_save_chapters_json_writes_chapter_texts(tmp_path):
    """save_chapters_json must write chapter id → content mapping."""
    import json
    from scripts.entity_extraction import save_chapters_json

    chapters = [
        {"id": "ch01", "title": "Ch 1", "content": "Hello world."},
        {"id": "ch02", "title": "Ch 2", "content": "Goodbye world."},
    ]
    out = tmp_path / "chapters.json"
    save_chapters_json(chapters, path=str(out))

    data = json.loads(out.read_text())
    assert data == {"chapters": {"ch01": "Hello world.", "ch02": "Goodbye world."}}


@pytest.fixture()
def custom_ontology_nlp():
    """Mimics models/wiki-ner-en: custom fiction labels, no tagger/parser."""
    nlp = spacy.blank("en")
    nlp.add_pipe("sentencizer")
    ruler = nlp.add_pipe("entity_ruler")
    ruler.add_patterns([
        {"label": "PERSON", "pattern": "Celaena"},
        {"label": "PLACE", "pattern": "Endovier"},
        {"label": "EVENT", "pattern": "Yulemas"},
        {"label": "FACTION", "pattern": [{"TEXT": "Silent"}, {"TEXT": "Assassins"}]},
    ])
    return nlp


def test_custom_ontology_labels_survive_extraction(custom_ontology_nlp):
    """PLACE/EVENT/FACTION from the fine-tuned model must not be dropped (STU-439)."""
    chapters = [{
        "id": "ch01",
        "title": "Chapter 1",
        "content": "Celaena walked to Endovier. Everyone celebrated Yulemas. The Silent Assassins waited.",
    }]
    result = extract_entities(chapters, custom_ontology_nlp)
    types_by_mention = {
        m: entry["type"]
        for entry in result["entities"].values()
        for m in entry["raw_mentions"]
    }
    assert types_by_mention.get("Celaena") == "PERSON"
    assert types_by_mention.get("Endovier") == "PLACE"
    assert types_by_mention.get("Yulemas") == "EVENT"
    assert types_by_mention.get("Silent Assassins") == "FACTION"  # first-order (STU-505)



def test_norp_types_faction_not_org():
    """NORP is a people-group (nationality, religious or political group), not
    an institution (STU-787)."""
    assert LABEL_TO_TYPE["NORP"] == "FACTION"
    assert LABEL_TO_TYPE["ORG"] == "ORG"

@requires_fr_lg
def test_pos_filter_rejects_verb_at_sentence_start():
    """Capitalized French verb at dialogue start must not appear as entity."""
    nlp = spacy.load("fr_core_news_lg")
    chapters = [
        {
            "id": "ch01",
            "content": (
                "Pedro Vidal tendit le manuscrit à Martín. "
                "— Regarde, il est là. "
                "— Avez-vous lu ce chapitre ? "
                "— Sériez-vous d'accord ?"
            ),
        }
    ]
    result = extract_entities(chapters, nlp)
    raw_mentions = [
        m
        for e in result["entities"].values()
        for m in e["raw_mentions"]
    ]
    assert "Regarde" not in raw_mentions
    assert "Avez" not in raw_mentions
    assert "Sériez" not in raw_mentions
    # True entities must survive
    assert any("Vidal" in m or "Martín" in m for m in raw_mentions)


@requires_en_sm
def test_main_exits_on_empty_entities():
    """main() must exit 1 with error JSON when no entities are extracted."""
    import subprocess
    import json as _json
    env = os.environ.copy()
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env["PYTHONPATH"] = (
        f"{repo_root}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else repo_root
    )

    # Chapters whose content produces zero named entities (no PERSON/PLACE/ORG)
    payload = _json.dumps({
        "additional_context": "spacy_model: en_core_web_sm",
        "previous_outputs": {
            "epub-parse": {
                "title": "Test",
                "author": None,
                "chapters": [
                    {"id": "ch01", "title": "Ch1", "content": "It was 42 degrees. The year was 1900."},
                ],
            }
        },
    })
    result = subprocess.run(
        [sys.executable, "scripts/entity_extraction.py"],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert result.returncode == 1, f"Expected exit 1, got {result.returncode}. stdout={result.stdout}"
    output = _json.loads(result.stdout)
    assert "error" in output, f"Expected error field in output: {output}"
    assert "no entities" in output["error"].lower(), f"Unexpected error message: {output['error']}"


def test_get_min_mentions_absolute_defaults_to_3():
    assert _get_min_mentions_absolute({}) == 3


def test_get_min_mentions_absolute_accepts_valid_int():
    assert _get_min_mentions_absolute({"min_mentions_absolute": 1}) == 1
    assert _get_min_mentions_absolute({"min_mentions_absolute": 3}) == 3
    assert _get_min_mentions_absolute({"min_mentions_absolute": 10}) == 10


def test_get_min_mentions_absolute_invalid_falls_back_and_warns(capsys):
    assert _get_min_mentions_absolute({"min_mentions_absolute": "abc"}) == 3
    captured = capsys.readouterr()
    assert "invalid min_mentions_absolute" in captured.err

    assert _get_min_mentions_absolute({"min_mentions_absolute": -1}) == 3
    captured = capsys.readouterr()
    assert "invalid min_mentions_absolute" in captured.err

    assert _get_min_mentions_absolute({"min_mentions_absolute": True}) == 3
    captured = capsys.readouterr()
    assert "invalid min_mentions_absolute" in captured.err


def test_filter_entities_by_min_mentions_excludes_below_threshold():
    entities_full = {
        "entity_001": {"type": "PERSON", "mention_count": 1, "mentions_by_chapter": {"ch01": ["m1"]}},
        "entity_002": {"type": "PERSON", "mention_count": 3, "mentions_by_chapter": {"ch01": ["m1", "m2", "m3"]}},
        "entity_003": {"type": "PLACE", "mention_count": 5, "mentions_by_chapter": {"ch01": ["m1", "m2", "m3"]}},
    }
    filtered = filter_entities_by_min_mentions(entities_full, min_mentions_absolute=3)
    assert set(filtered.keys()) == {"entity_002", "entity_003"}


def test_filter_entities_by_min_mentions_exempts_role_seed_below_threshold():
    """STU-778: a role-seeded entity (e.g. "Father") is kept below the floor."""
    entities_full = {
        "entity_001": {"type": "PERSON", "mention_count": 1, "raw_mentions": ["Father"]},
        "entity_002": {"type": "PERSON", "mention_count": 1, "raw_mentions": ["Random"]},
    }
    filtered = filter_entities_by_min_mentions(
        entities_full, min_mentions_absolute=3, role_seed_keys=frozenset({"father"})
    )
    assert set(filtered.keys()) == {"entity_001"}


@requires_en_sm
def test_main_writes_only_entities_meeting_min_mentions_threshold(tmp_path):
    """main() should exclude low-mention entities from persons_full.json."""
    import json as _json
    import subprocess
    env = os.environ.copy()
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env["PYTHONPATH"] = (
        f"{repo_root}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else repo_root
    )

    book_yaml = tmp_path / "library" / "author" / "series" / "books" / "book.yaml"
    book_yaml.parent.mkdir(parents=True, exist_ok=True)
    book_yaml.write_text("description: test", encoding="utf-8")

    payload = _json.dumps({
        "additional_context": (
            f"file_path: {book_yaml}\n"
            "spacy_model: en_core_web_sm\n"
            "min_mentions_absolute: 3\n"
        ),
        "previous_outputs": {
            "epub-parse": {
                "title": "Test",
                "author": None,
                "chapters": [
                    {
                        "id": "ch01",
                        "title": "Ch1",
                        "content": "Alice met Bob. Alice smiled. Alice waved.",
                    },
                ],
            }
        },
    })

    result = subprocess.run(
        [sys.executable, "scripts/entity_extraction.py"],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert result.returncode == 0, f"Expected exit 0, got {result.returncode}. stderr={result.stderr}"

    processing = book_yaml.parent.parent / "processing_output" / "book"
    persons_data = _json.loads((processing / "persons_full.json").read_text(encoding="utf-8"))
    all_mentions = [
        mention
        for entity in persons_data["persons_full"].values()
        for mention in entity.get("raw_mentions", [])
    ]
    assert any("Alice" in mention for mention in all_mentions), f"Expected Alice in {all_mentions}"


@requires_en_sm
def test_main_synthesizes_role_seeded_entity_below_min_mentions(tmp_path):
    """STU-778: a book-declared role word with a single, never-repeated,
    never-proper-named mention ("your Father had an accident") still reaches
    persons_full.json, bypassing min_mentions_absolute."""
    import json as _json
    import subprocess
    env = os.environ.copy()
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env["PYTHONPATH"] = (
        f"{repo_root}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else repo_root
    )

    book_yaml = tmp_path / "library" / "author" / "series" / "books" / "book.yaml"
    book_yaml.parent.mkdir(parents=True, exist_ok=True)
    book_yaml.write_text("description: test", encoding="utf-8")

    payload = _json.dumps({
        "additional_context": (
            f"file_path: {book_yaml}\n"
            "spacy_model: en_core_web_sm\n"
            "min_mentions_absolute: 3\n"
            "classification:\n"
            "  roles_naming_one_character: [father]\n"
        ),
        "previous_outputs": {
            "epub-parse": {
                "title": "Test",
                "author": None,
                "chapters": [
                    {
                        "id": "ch01",
                        "title": "Ch1",
                        "content": (
                            "Alice met Bob. Alice smiled. Alice waved. "
                            "Your Father had an accident there; he was put in a pie."
                        ),
                    },
                ],
            }
        },
    })

    result = subprocess.run(
        [sys.executable, "scripts/entity_extraction.py"],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert result.returncode == 0, f"Expected exit 0, got {result.returncode}. stderr={result.stderr}"

    processing = book_yaml.parent.parent / "processing_output" / "book"
    persons_data = _json.loads((processing / "persons_full.json").read_text(encoding="utf-8"))
    all_mentions = [
        mention
        for entity in persons_data["persons_full"].values()
        for mention in entity.get("raw_mentions", [])
    ]
    assert "Father" in all_mentions, f"Expected Father in {all_mentions}"
    assert all("Bob" not in mention for mention in all_mentions), f"Bob should be filtered out: {all_mentions}"


# --- Word-boundary cue matching in _retag_entity_type_from_context ---
# Substring matching used to retag every protagonist of place-heavy prose
# ('sea' hit 'seawall', 'port' hit 'Port Saffron', 'miss' hit 'mission').


def test_retag_place_cue_requires_whole_word():
    """'seawall'/'important' must not fire the 'sea'/'port' place cues."""
    entity = {
        "type": "PERSON",
        "raw_mentions": ["Elias Thorn"],
        "mentions_by_chapter": {
            "ch01": [
                "Elias Thorn walked along the seawall at dusk.",
                "Elias Thorn made an important decision that night.",
            ]
        },
    }
    assert _retag_entity_type_from_context(entity) == "PERSON"


def test_standalone_place_cue_word_no_longer_forces_place():
    entity = {
        "type": "PERSON",
        "raw_mentions": ["Endovier"],
        "mentions_by_chapter": {
            "ch01": [
                "The sea surrounded Endovier on three sides.",
                "Endovier was a camp carved into the mountains.",
            ]
        },
    }
    assert _retag_entity_type_from_context(entity) == "PERSON"


def test_retag_person_cue_requires_whole_word():
    """'mission' must not fire the 'miss' person cue on an ORG."""
    entity = {
        "type": "ORG",
        "raw_mentions": ["Salt Guild"],
        "mentions_by_chapter": {
            "ch01": ["The Salt Guild gave them a mission along the coast."]
        },
    }
    assert _retag_entity_type_from_context(entity) == "ORG"


def test_retag_person_cue_inside_hyphenated_name_is_no_cue():
    """STU-2347: 'dame' in 'Notre-Dame' must not type a bridge named beside it PERSON."""
    entity = {
        "type": "PLACE",
        "raw_mentions": ["Pont-aux-Meuniers"],
        "mentions_by_chapter": {
            "ch01": ["Trois ponts : le pont Notre-Dame, le Pont-au-Change et le Pont-aux-Meuniers."]
        },
    }
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("fr")) == "PLACE"


def test_retag_person_cue_far_from_the_mention_is_no_cue():
    """STU-2350: a title about someone else in the sentence says nothing about the mention."""
    entity = {
        "type": "PLACE",
        "raw_mentions": ["Pont-au-Change"],
        "mentions_by_chapter": {
            "ch01": ["Gringoire traversa le Pont-au-Change en songeant au cortège du roi et de madame la duchesse."]
        },
    }
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("fr")) == "PLACE"


@pytest.mark.parametrize(
    ("name", "context", "language"),
    [
        ("Alger", "Les vassaux du roi d'Alger arrivèrent.", "fr"),
        ("Allemagne", "Il parla de l’empereur d’Allemagne.", "fr"),
        ("Bohemia", "The envoy of the king of Bohemia arrived.", "en"),
        ("Ellenora", "Le capitaine de l'Ellenora salua.", "fr"),
        ("Bourgogne", "Il attendait monsieur le duc de Bourgogne.", "fr"),
    ],
)
def test_retag_person_cue_naming_someone_by_the_place_is_no_cue(name, context, language):
    """STU-2350: 'roi d'Alger' is a person named by a place, not person evidence for Alger."""
    entity = {"type": "PLACE", "raw_mentions": [name], "mentions_by_chapter": {"ch01": [context]}}
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words(language)) == "PLACE"


def test_retag_person_cue_next_to_the_mention_still_counts():
    entity = {
        "type": "PLACE",
        "raw_mentions": ["Gondelaurier"],
        "mentions_by_chapter": {"ch01": ["Elle salua madame Gondelaurier avec respect."]},
    }
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("fr")) == "PERSON"


def test_retags_place_to_person_after_a_person_preposition():
    """STU-2350: 'chez la Falourdel' is person evidence a title-free name carries."""
    entity = {
        "type": "PLACE",
        "raw_mentions": ["Falourdel"],
        "mentions_by_chapter": {"ch01": ["Il la mena chez la Falourdel, au pont Saint-Michel."]},
    }
    assert _retag_entity_type_from_context(entity, cue_words=_load_cue_words("fr")) == "PERSON"


def test_retag_mention_match_requires_whole_word():
    """Mention 'Vale' must not match inside 'valeur'-like words."""
    entity = {
        "type": "PERSON",
        "raw_mentions": ["Vale"],
        "mentions_by_chapter": {
            # 'vale' appears only inside 'valentine'; the standalone city
            # cue in the same sentence must therefore not score.
            "ch01": ["The valentine card mentioned a city far away."]
        },
    }
    assert _retag_entity_type_from_context(entity) == "PERSON"


# --- _audit_ner_labels tests (STU-439) ---


def test_audit_warns_on_unknown_ner_label(capsys):
    """A model emitting labels outside KEPT_LABELS ∪ IGNORED_LABELS must warn (STU-439)."""
    nlp = spacy.blank("en")
    ner = nlp.add_pipe("ner")
    ner.add_label("ARTIFACT")
    _audit_ner_labels(nlp)
    err = capsys.readouterr().err
    assert "[WARN]" in err
    assert "ARTIFACT" in err


def test_audit_silent_for_kept_and_ignored_labels(capsys):
    """Custom ontology + deliberately-ignored stock labels: no warning."""
    nlp = spacy.blank("en")
    ner = nlp.add_pipe("ner")
    for label in ("PERSON", "PLACE", "ORG", "FACTION", "EVENT", "DATE", "CARDINAL", "MISC"):
        ner.add_label(label)
    _audit_ner_labels(nlp)
    assert capsys.readouterr().err == ""


def test_audit_without_ner_pipe_is_silent(capsys):
    nlp = spacy.blank("en")
    _audit_ner_labels(nlp)
    assert capsys.readouterr().err == ""


# --- _is_valid_span and _warn_if_no_pos_tagger tests (STU-439) ---


@requires_en_sm
def test_is_valid_span_rejects_verb_when_pos_available(nlp):
    doc = nlp("He said hello to Marion yesterday.")
    span = Span(doc, 1, 2, label="PERSON")  # "said", pos_ == VERB
    assert _is_valid_span(span) is False


@requires_en_sm
def test_is_valid_span_rejects_capitalised_pronoun(nlp):
    """A zero-shot NER asked for `person name` types a sentence-initial "She" as
    PERSON, and it clears the other filters: capitalised, 3 chars, and repeated
    often enough to survive min_mentions. POS is what actually knows (STU-521)."""
    doc = nlp("She was escorted to Endovier.")
    span = Span(doc, 0, 1, label="PERSON")  # "She", pos_ == PRON
    assert _is_valid_span(span) is False


def test_is_valid_span_skips_pos_check_without_tagger():
    """Tagger-less model (e.g. wiki-ner-en): POS filter is an explicit no-op (STU-439)."""
    blank = spacy.blank("en")
    doc = blank("He said hello to Marion yesterday.")
    span = Span(doc, 1, 2, label="PERSON")  # same span, but pos_ is empty
    assert _is_valid_span(span) is True


def test_is_valid_span_dash_rejection_survives_missing_pos():
    """The dialogue-dash check does not depend on POS and must stay active."""
    blank = spacy.blank("en")
    doc = blank("— Regarde toi.")  # tokens: ['—', 'Regarde', 'toi', '.']
    span = Span(doc, 1, 2, label="PERSON")  # "Regarde", preceded by dash
    assert _is_valid_span(span) is False


def test_warns_when_model_has_no_tagger(capsys):
    blank = spacy.blank("en")
    _warn_if_no_pos_tagger(blank)
    err = capsys.readouterr().err
    assert "[WARN]" in err
    assert "POS filters disabled" in err


@requires_en_sm
def test_no_warning_when_tagger_present(nlp, capsys):
    _warn_if_no_pos_tagger(nlp)
    assert capsys.readouterr().err == ""


def test_custom_model_labels_are_mapped_and_kept():
    from scripts.entity_extraction import LABEL_TO_TYPE, KEPT_LABELS
    # custom wiki-ner-en model labels: {PERSON, PLACE, FACTION, ORG, EVENT}
    assert LABEL_TO_TYPE["PLACE"] == "PLACE"
    assert LABEL_TO_TYPE["FACTION"] == "FACTION"  # first-order (STU-505)
    assert LABEL_TO_TYPE["EVENT"] == "EVENT"
    for lab in ("PLACE", "FACTION", "EVENT"):
        assert lab in KEPT_LABELS
    # standard-model labels still mapped (backward compat)
    assert LABEL_TO_TYPE["PERSON"] == "PERSON"
    assert LABEL_TO_TYPE["GPE"] == "PLACE"
    assert LABEL_TO_TYPE["ORG"] == "ORG"
    # KEPT_LABELS is derived from the map (can't drift)
    assert KEPT_LABELS == frozenset(LABEL_TO_TYPE)


def test_person_with_place_dense_context_stays_person():
    # Arobynn Hamel is a person whose introduction is place-dense. The custom
    # model labels him PERSON; ambient place words must NOT retag him to PLACE.
    entity = {
        "type": "PERSON",
        "raw_mentions": ["Arobynn Hamel"],
        "mentions_by_chapter": {
            "C05": [
                "Arobynn Hamel found her half-submerged on the banks of a frozen "
                "river and brought her to his keep on the border between Adarlan "
                "and Terrasen.",
            ]
        },
    }
    assert _retag_entity_type_from_context(entity) == "PERSON"


def test_full_file_drift_raises(tmp_path):
    """A *_full.json record with an unknown key must fail validated load (STU-447)."""
    import json
    from wiki_creator import studio_io
    from wiki_creator.studio_io import ArtifactSchemaError
    p = tmp_path / "persons_full.json"
    p.write_text(json.dumps({"persons_full": {"e1": {"type": "PERSON", "raw_mentions": [], "first_seen": "c1", "mention_count": 1, "surprise": 9}}}))
    with pytest.raises(ArtifactSchemaError, match="surprise"):
        studio_io.load_full_file(p, "persons_full")


def test_full_file_spans_round_trip(tmp_path):
    """A populated mention_spans_by_chapter round-trips through load_full_file as MentionSpan (STU-489)."""
    import json
    from wiki_creator import studio_io
    from wiki_creator.types import MentionSpan
    p = tmp_path / "persons_full.json"
    p.write_text(json.dumps({"persons_full": {"e1": {
        "type": "PERSON", "raw_mentions": ["Celaena"], "first_seen": "c1", "mention_count": 1,
        "mention_spans_by_chapter": {"c1": [{"surface": "Celaena", "start": 10, "end": 17}]},
    }}}))
    records = studio_io.load_full_file(p, "persons_full")
    span = records["e1"].mention_spans_by_chapter["c1"][0]
    assert span == MentionSpan(surface="Celaena", start=10, end=17)


@requires_en_sm
def test_main_records_the_ner_config_it_extracted_under(tmp_path, monkeypatch):
    """Without it, a `ner` flip leaves the cached extraction standing (STU-560)."""
    import io
    import json as _json

    import yaml as _yaml

    from scripts import entity_extraction as stage
    from wiki_creator.ner import EXTRACTION_CONFIG_FILE

    books_dir = tmp_path / "author" / "series" / "books"
    books_dir.mkdir(parents=True)
    epub = books_dir / "01-a-book.epub"
    epub.write_bytes(b"not a real epub - only the path is used")
    processing = tmp_path / "author" / "series" / "processing_output" / "01-a-book"

    chapters = [
        {
            "id": "c01",
            "title": "Chapter 1",
            "content": "Harry Potter lived at number four, Privet Drive. Harry Potter was a wizard.",
        }
    ]
    payload = {
        "additional_context": _yaml.safe_dump(
            {"file_path": str(epub), "language": "en", "spacy_model": "en_core_web_sm", "min_mentions_absolute": 1}
        ),
        "previous_outputs": {"epub-parse": {"chapters": chapters}},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(_json.dumps(payload)))
    monkeypatch.setattr("sys.stdout", io.StringIO())

    stage.main()

    recorded = _json.loads((processing / EXTRACTION_CONFIG_FILE).read_text())
    assert recorded == {"ner": {"invented_names": False, "model": stage._ner_config(None).model, "threshold": 0.5, "character_names": [], "place_names": []}}



@requires_en_sm
def test_main_types_a_declared_place_name_place(tmp_path, monkeypatch):
    """STU-2341: `ner.place_names` reaches extract_entities and lands in places_full.json."""
    import io
    import json as _json

    import yaml as _yaml

    from scripts import entity_extraction as stage

    books_dir = tmp_path / "author" / "series" / "books"
    books_dir.mkdir(parents=True)
    epub = books_dir / "01-a-book.epub"
    epub.write_bytes(b"not a real epub - only the path is used")
    processing = tmp_path / "author" / "series" / "processing_output" / "01-a-book"
    content = "Harry Potter lived at number four, Privet Drive. Harry Potter was a wizard."
    payload = {
        "additional_context": _yaml.safe_dump({
            "file_path": str(epub), "language": "en", "spacy_model": "en_core_web_sm",
            "min_mentions_absolute": 1, "ner": {"place_names": ["Harry Potter"]},
        }),
        "previous_outputs": {"epub-parse": {"chapters": [{"id": "c01", "title": "Chapter 1", "content": content}]}},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(_json.dumps(payload)))
    monkeypatch.setattr("sys.stdout", io.StringIO())

    stage.main()

    places = _json.loads((processing / "places_full.json").read_text())
    assert "Harry Potter" in {e["raw_mentions"][0] for e in next(iter(places.values())).values()}

def test_main_reads_chapters_from_section_filter_not_positionally(monkeypatch):
    """STU-588: the tagged chapters come from section-filter, read by name — never
    the positionally-first stage. epub-parse inserted first with chapters, section-
    filter second with none: keyed read picks section-filter (empty) and exits;
    the old `next(iter(...))` would have picked epub-parse's untagged chapters."""
    import io
    import json as _json

    from scripts import entity_extraction as stage

    payload = {
        "additional_context": "file_path: dummy.epub\nlanguage: en\n",
        "previous_outputs": {
            "epub-parse": {"chapters": [{"id": "c01", "title": "One", "content": "text"}]},
            "section-filter": {"chapters": []},
        },
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(_json.dumps(payload)))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)

    with pytest.raises(SystemExit) as exc:
        stage.main()
    assert exc.value.code == 1
    assert "chapters" in _json.loads(out.getvalue())["error"]


# --- Input-keyed extraction cache (STU-631) ---


def test_extraction_cache_key_moves_on_ner_flip_and_chapters():
    """The key must move when either input the stage consumes moves (STU-631)."""
    from scripts.entity_extraction import _extraction_cache_key

    chapters = [{"id": "c01", "title": "One", "content": "Alice met Bob."}]
    base = _extraction_cache_key(chapters, {})
    assert _extraction_cache_key(chapters, {"ner": {"invented_names": True}}) != base
    assert _extraction_cache_key(chapters, {"ner": {"threshold": 0.3}}) != base
    other = [{"id": "c01", "title": "One", "content": "Alice met Carol."}]
    assert _extraction_cache_key(other, {}) != base
    assert _extraction_cache_key(chapters, {}) == base  # deterministic


def test_extraction_cache_key_moves_on_extractor_change(monkeypatch, tmp_path):
    """Same chapters and ner block, changed extractor: the key must move (STU-2020)."""
    import scripts.entity_extraction as ee

    source = tmp_path / "extractor.py"
    source.write_text("v1", encoding="utf-8")
    monkeypatch.setattr(ee, "EXTRACTOR_SOURCES", (source,))
    chapters = [{"id": "c01", "title": "One", "content": "Alice met Bob."}]
    base = ee._extraction_cache_key(chapters, {})
    assert ee._extraction_cache_key(chapters, {}) == base

    source.write_text("v2", encoding="utf-8")
    assert ee._extraction_cache_key(chapters, {}) != base

    source.write_text("v1", encoding="utf-8")
    monkeypatch.setattr(ee, "ner_label_map", lambda: {"NORP": "FACTION"})
    assert ee._extraction_cache_key(chapters, {}) != base


def test_extractor_sources_cover_the_extraction_code_and_cue_words():
    import scripts.entity_extraction as ee

    names = {p.name for p in ee.EXTRACTOR_SOURCES}
    assert {"entity_extraction.py", "gliner_ner.py", "en.json", "fr.json"} <= names


def _run_extraction(stage, epub, chapters, extra=None):
    import io
    import json as _json

    import yaml as _yaml

    cfg = {"file_path": str(epub), "language": "en", "spacy_model": "en_core_web_sm", "min_mentions_absolute": 1}
    cfg.update(extra or {})
    payload = {
        "additional_context": _yaml.safe_dump(cfg),
        "previous_outputs": {"epub-parse": {"chapters": chapters}},
    }
    import unittest.mock as _mock

    with _mock.patch("sys.stdin", io.StringIO(_json.dumps(payload))):
        out = io.StringIO()
        with _mock.patch("sys.stdout", out):
            stage.main()
    return out.getvalue()


@requires_en_sm
def test_extraction_cache_hit_skips_the_extraction_pass(tmp_path, monkeypatch):
    """A warm run with identical inputs loads from disk, never re-running spaCy/GLiNER."""
    from scripts import entity_extraction as stage

    books_dir = tmp_path / "author" / "series" / "books"
    books_dir.mkdir(parents=True)
    epub = books_dir / "01-a-book.epub"
    epub.write_bytes(b"only the path is used")
    chapters = [
        {"id": "c01", "title": "One", "content": "Harry Potter lived on Privet Drive. Harry Potter was a wizard."}
    ]

    cold = _run_extraction(stage, epub, chapters)

    spy = monkeypatch  # readability
    calls = []
    real_extract = stage.extract_entities
    spy.setattr(stage, "extract_entities", lambda *a, **k: calls.append(1) or real_extract(*a, **k))

    warm = _run_extraction(stage, epub, chapters)
    assert calls == [], "warm run must not re-run extraction on an unchanged input"
    assert warm == cold


@requires_en_sm
def test_extraction_cache_reextracts_on_fingerprint_change(tmp_path, monkeypatch):
    """A `ner` change moves the fingerprint and forces a fresh extraction pass (STU-631)."""
    from scripts import entity_extraction as stage

    books_dir = tmp_path / "author" / "series" / "books"
    books_dir.mkdir(parents=True)
    epub = books_dir / "01-a-book.epub"
    epub.write_bytes(b"only the path is used")
    chapters = [
        {"id": "c01", "title": "One", "content": "Harry Potter lived on Privet Drive. Harry Potter was a wizard."}
    ]

    _run_extraction(stage, epub, chapters)

    calls = []
    real_extract = stage.extract_entities
    monkeypatch.setattr(stage, "extract_entities", lambda *a, **k: calls.append(1) or real_extract(*a, **k))

    _run_extraction(stage, epub, chapters, extra={"ner": {"threshold": 0.3}})
    assert calls == [1], "a fingerprint change must invalidate the cache"


# --- demonyms (STU-787) ---

@pytest.fixture()
def fr_demonym_nlp():
    """fr_core_news types demonyms LOC or MISC; it has no NORP label."""
    nlp = spacy.blank("fr")
    nlp.add_pipe("sentencizer")
    ruler = nlp.add_pipe("entity_ruler")
    ruler.add_patterns([
        {"label": "LOC", "pattern": "Prussiens"},
        {"label": "MISC", "pattern": "Anglais"},
        {"label": "LOC", "pattern": "Rouen"},
        {"label": "PER", "pattern": "Normand"},
    ])
    return nlp


def _types(result):
    return {e["raw_mentions"][0]: e["type"] for e in result["entities"].values()}


def test_demonym_is_retyped_faction(fr_demonym_nlp):
    chapters = [{"id": "ch01", "content": "Les Prussiens prirent Rouen. Les Anglais attendaient."}]
    types = _types(extract_entities(chapters, fr_demonym_nlp, cue_words=_load_cue_words("fr")))
    assert types == {"Prussiens": "FACTION", "Rouen": "PLACE", "Anglais": "FACTION"}


def test_demonym_person_span_is_left_alone(fr_demonym_nlp):
    chapters = [{"id": "ch01", "content": "Normand entra."}]
    types = _types(extract_entities(chapters, fr_demonym_nlp, cue_words=_load_cue_words("fr")))
    assert types == {"Normand": "PERSON"}


def test_demonym_needs_the_gazetteer(fr_demonym_nlp):
    chapters = [{"id": "ch01", "content": "Les Prussiens prirent Rouen."}]
    types = _types(extract_entities(chapters, fr_demonym_nlp, cue_words=_load_cue_words("en")))
    assert types == {"Prussiens": "PLACE", "Rouen": "PLACE"}


def test_demonym_gazetteer_matches_plural_not_feminine():
    demonyms = _load_cue_words("fr")["demonyms"]
    assert {"prussien", "prussiens", "allemands", "français"} <= demonyms
    assert "marseillaise" not in demonyms


def test_retype_demonym_ignores_lowercase(fr_demonym_nlp):
    doc = fr_demonym_nlp("les prussiens")
    span = Span(doc, 1, 2, label="LOC")
    assert _retype_demonym(span, _load_cue_words("fr")).label_ == "LOC"


@requires_fr_lg
def test_demonyms_type_faction_with_the_stock_french_model():
    nlp = spacy.load("fr_core_news_lg")
    chapters = [{
        "id": "ch01",
        "content": (
            "Les Prussiens entrèrent dans Rouen au matin. "
            "On disait que l'Allemand était cruel. "
            "Les Français avaient fui vers Dieppe."
        ),
    }]
    types = _types(extract_entities(chapters, nlp, cue_words=_load_cue_words("fr")))
    assert types["Prussiens"] == "FACTION"
    assert types["Allemand"] == "FACTION"
    assert types["Français"] == "FACTION"
    assert types["Rouen"] == "PLACE"


class _LocTypingNlp:
    """Blank French pipeline typing each listed word LOC, as fr_core_news_lg does a bare surname."""

    def __init__(self, *loc_words):
        self._nlp = spacy.blank("fr")
        self._nlp.add_pipe("sentencizer")
        self._loc_words = set(loc_words)

    def __call__(self, text):
        doc = self._nlp(text)
        doc.ents = [Span(doc, t.i, t.i + 1, label="LOC") for t in doc if t.text in self._loc_words]
        return doc


def _loc_types(content, *loc_words):
    chapters = [{"id": "ch01", "content": content}]
    return _types(extract_entities(
        chapters, _LocTypingNlp(*loc_words), cue_words=_load_cue_words("fr"), retag_from_context=False
    ))


@pytest.mark.parametrize(
    "content",
    [
        "Le comte de Bréville se taisait.",
        "La comtesse de Bréville souriait.",
        "Mme de Bréville lui proposa sa chaufferette.",
        "Il salua la marquise d’Harcourt.",
        "Le baron Bréville entra.",
    ],
)
def test_loc_surname_after_a_surname_title_is_retyped_person(content):
    """STU-780: fr_core_news_lg types a bare noble surname LOC; the title says it is a name."""
    surname = "Harcourt" if "Harcourt" in content else "Bréville"
    assert _loc_types(content, surname) == {surname: "PERSON"}


@pytest.mark.parametrize(
    "content,place",
    [
        ("Ils quittèrent la ville de Rouen.", "Rouen"),
        ("La voiture arriva à Tôtes.", "Tôtes"),
        ("Le curé de Tôtes passa.", "Tôtes"),
    ],
)
def test_loc_without_a_surname_title_stays_place(content, place):
    assert _loc_types(content, place) == {place: "PLACE"}


def test_titled_mentions_must_be_at_least_half_of_the_entity():
    """One 'comte de Paris' does not retype a city the book names everywhere else."""
    content = "Le comte de Paris dormait. Paris brûlait. On quitta Paris. Paris était loin."
    assert _loc_types(content, "Paris") == {"Paris": "PLACE"}
    content = "La comtesse de Bréville dormait. Mme de Bréville rit. La fortune des Bréville."
    assert _loc_types(content, "Bréville") == {"Bréville": "PERSON"}


class _LabeledNlp:
    """Blank French pipeline labeling each listed surface, in text order, with its label."""

    def __init__(self, labels):
        self._nlp = spacy.blank("fr")
        self._nlp.add_pipe("sentencizer")
        self._labels = labels

    def __call__(self, text):
        doc = self._nlp(text)
        ents, labels = [], iter(self._labels)
        for surface, label in labels:
            start = text.index(surface, ents[-1].end_char if ents else 0)
            ents.append(doc.char_span(start, start + len(surface), label=label))
        doc.ents = ents
        return doc


def _labeled_types(content, labels):
    chapters = [{"id": "ch01", "content": content}]
    return _types(extract_entities(
        chapters, _LabeledNlp(labels), cue_words=_load_cue_words("fr"), retag_from_context=False
    ))


def test_a_name_first_labeled_loc_but_mostly_per_is_a_person():
    """STU-2319: a person the model labels LOC first is typed by most of its mentions."""
    content = "Il alla voir Petra Cotes. Petra Cotes riait. Petra Cotes dit non."
    labels = [("Petra Cotes", "LOC"), ("Petra Cotes", "PER"), ("Petra Cotes", "PER")]
    assert _labeled_types(content, labels) == {"Petra Cotes": "PERSON"}


def test_a_name_after_chez_reads_as_a_person():
    content = "Il dormit chez Petra Cotes. Petra Cotes riait. Il revint chez Petra Cotes. Petra Cotes chantait."
    assert _labeled_types(content, [("Petra Cotes", "LOC")] * 4) == {"Petra Cotes": "PERSON"}


def test_a_place_with_one_per_label_stays_a_place():
    content = "Drake attaqua Riohacha. On quitta Riohacha. Il vivait à Riohacha."
    labels = [("Drake", "PER"), ("Riohacha", "LOC"), ("Riohacha", "PER"), ("Riohacha", "LOC")]
    assert _labeled_types(content, labels)["Riohacha"] == "PLACE"


def test_a_per_label_after_a_place_preposition_does_not_read_as_a_person():
    """Voyage au centre de la Terre: fr_core_news_lg labels 'arrivée à Stapi' PER."""
    content = "Le village de Stapi dormait. On arriva à Stapi. Il resta à Stapi. Il quitta Stapi."
    labels = [("Stapi", "LOC"), ("Stapi", "PER"), ("Stapi", "PER"), ("Stapi", "PER")]
    assert _labeled_types(content, labels) == {"Stapi": "PLACE"}


def test_a_name_first_labeled_per_but_mostly_after_a_place_preposition_is_a_place():
    """STU-2348: Voyage's 'professeur au Johannaeum', labeled PER."""
    content = "Il enseignait au Johannaeum. On riait au Johannaeum. Le Johannaeum dormait."
    assert _labeled_types(content, [("Johannaeum", "PER")] * 3) == {"Johannaeum": "PLACE"}


def test_a_person_mostly_labeled_loc_stays_a_person():
    """STU-2348: fr_core_news_lg labels Graüben LOC more often than PER; the label does not vote."""
    content = "Graüben riait. Le portrait de Graüben. Il dit à Graüben adieu. Ma petite Graüben pleurait."
    labels = [("Graüben", "PER"), ("Graüben", "LOC"), ("Graüben", "LOC"), ("Graüben", "LOC")]
    assert _labeled_types(content, labels) == {"Graüben": "PERSON"}


def test_the_owner_of_an_establishment_is_a_person():
    """STU-2323: Catarino, mostly 'l'établissement de Catarino', once 'chez Catarino'."""
    content = (
        "Il entra dans l'établissement de Catarino. On but à l'établissement de Catarino. "
        "Il revint au magasin de Catarino. Il dormit chez Catarino."
    )
    assert _labeled_types(content, [("Catarino", "LOC")] * 4) == {"Catarino": "PERSON"}


def test_a_name_only_given_as_an_establishment_stays_a_place():
    content = "Il entra dans l'établissement de Catarino. On but à l'établissement de Catarino."
    assert _labeled_types(content, [("Catarino", "LOC")] * 2) == {"Catarino": "PLACE"}


def test_a_first_name_labeled_loc_beside_its_full_name_is_a_person():
    """STU-2326: 'Amparo' alone is labeled LOC, 'Amparo Moscote' PER."""
    content = "Amparo Moscote arriva. Amparo, seize ans, riait. Amparo fut un modèle."
    labels = [("Amparo Moscote", "PER"), ("Amparo", "LOC"), ("Amparo", "LOC")]
    assert _labeled_types(content, labels) == {"Amparo Moscote": "PERSON", "Amparo": "PERSON"}


def test_a_town_written_as_a_place_stays_a_place_beside_a_person_named_from_it():
    content = "Macondo Buendia arriva. Il vivait à Macondo. Macondo dormait."
    labels = [("Macondo Buendia", "PER"), ("Macondo", "LOC"), ("Macondo", "LOC")]
    assert _labeled_types(content, labels)["Macondo"] == "PLACE"


def test_a_town_named_like_a_surname_stays_a_place():
    content = "Pietro Crespi arriva. On quitta Crespi. Il vivait à Crespi."
    labels = [("Pietro Crespi", "PER"), ("Crespi", "LOC"), ("Crespi", "LOC")]
    assert _labeled_types(content, labels)["Crespi"] == "PLACE"


def test_the_road_to_a_town_stays_a_place():
    content = "Il prit la route de Riohacha. La route de Riohacha montait. Il dormit chez Riohacha."
    assert _labeled_types(content, [("Riohacha", "LOC")] * 3) == {"Riohacha": "PLACE"}


def test_a_hyphenated_epithet_on_a_person_name_is_a_person():
    """STU-2319: 'Remedios-la-belle', mostly labeled LOC, is Remedios's epithet."""
    content = (
        "Remedios dormait. Remedios-la-belle passa. On vit Remedios-la-belle. "
        "Remedios-la-belle monta au ciel."
    )
    labels = [("Remedios", "PER"), ("Remedios-la-belle", "LOC"),
              ("Remedios-la-belle", "PER"), ("Remedios-la-belle", "LOC")]
    assert _labeled_types(content, labels)["Remedios-la-belle"] == "PERSON"


def test_an_epithet_seen_before_its_loc_first_head_is_a_person():
    """The head's vote runs before the epithet check, whatever the insertion order."""
    content = "Remedios-la-belle passa. Il vit Remedios. Remedios riait. Remedios dormait."
    labels = [("Remedios-la-belle", "LOC"), ("Remedios", "LOC"),
              ("Remedios", "PER"), ("Remedios", "PER")]
    assert _labeled_types(content, labels) == {"Remedios-la-belle": "PERSON", "Remedios": "PERSON"}


def test_a_hyphenated_place_name_stays_a_place():
    content = "Louis dormait. Il partit pour Port-Louis. On quitta Port-Louis."
    labels = [("Louis", "PER"), ("Port-Louis", "LOC"), ("Port-Louis", "LOC")]
    assert _labeled_types(content, labels)["Port-Louis"] == "PLACE"
    content = "Saint dormait. Il partit pour Saint-Malo. On quitta Saint-Malo."
    labels = [("Saint", "PER"), ("Saint-Malo", "LOC"), ("Saint-Malo", "LOC")]
    assert _labeled_types(content, labels)["Saint-Malo"] == "PLACE"



def test_a_declared_place_is_a_place_whatever_the_model_and_the_cues_say():
    """STU-2341: 'Notre-Dame' is labeled PER and its own 'Dame' is a person cue."""
    content = "Il vit Notre-Dame. La façade de Notre-Dame brillait. Il entra dans Notre-Dame."
    labels = [("Notre-Dame", "PER"), ("Notre-Dame", "PER"), ("Notre-Dame", "LOC")]
    chapters = [{"id": "ch01", "content": content}]
    cue_words = _load_cue_words("fr")
    assert _types(extract_entities(chapters, _LabeledNlp(labels), cue_words=cue_words)) == {"Notre-Dame": "PERSON"}
    assert _types(extract_entities(
        chapters, _LabeledNlp(labels), cue_words=cue_words, place_names=frozenset({"notre-dame"})
    )) == {"Notre-Dame": "PLACE"}

def test_a_bare_misc_surname_of_a_full_name_is_a_person():
    """STU-2340: fr_core_news_lg labels 'Pierre Gringoire' PER, bare 'Gringoire' MISC."""
    content = "Pierre Gringoire entra. Gringoire riait. On vit Gringoire."
    labels = [("Pierre Gringoire", "PER"), ("Gringoire", "MISC"), ("Gringoire", "MISC")]
    assert _labeled_types(content, labels) == {"Pierre Gringoire": "PERSON", "Gringoire": "PERSON"}


def test_a_bare_misc_name_after_a_surname_title_is_a_person():
    content = "Il salua monsieur Phoebus. Phoebus riait."
    assert _labeled_types(content, [("Phoebus", "MISC")] * 2) == {"Phoebus": "PERSON"}


def test_misc_mentions_of_a_person_join_it():
    content = "Quasimodo sonnait. Quasimodo dormait. Quasimodo riait."
    labels = [("Quasimodo", "PER"), ("Quasimodo", "MISC"), ("Quasimodo", "MISC")]
    chapters = [{"id": "ch01", "content": content}]
    result = extract_entities(chapters, _LabeledNlp(labels), cue_words=_load_cue_words("fr"), retag_from_context=False)
    (entity,) = result["entities"].values()
    assert entity["mention_count"] == 3
    assert [s["start"] for s in entity["mention_spans_by_chapter"]["ch01"]] == [0, 19, 38]


def test_misc_mentions_outnumbering_a_non_person_homonym_retype_it():
    content = "Pierre Gringoire entra. Gringoire parla. Gringoire riait. Gringoire dormait."
    labels = [("Pierre Gringoire", "PER"), ("Gringoire", "ORG"), ("Gringoire", "MISC"), ("Gringoire", "MISC")]
    assert _labeled_types(content, labels)["Gringoire"] == "PERSON"


def test_a_misc_place_keeps_its_place_mentions_only():
    content = "Il vivait à Paris. On quitta Paris. Le comte Jean Paris rit. Paris!"
    labels = [("Paris", "LOC"), ("Paris", "LOC"), ("Jean Paris", "PER"), ("Paris", "MISC")]
    result = extract_entities(
        [{"id": "ch01", "content": content}], _LabeledNlp(labels),
        cue_words=_load_cue_words("fr"), retag_from_context=False,
    )
    (paris,) = [e for e in result["entities"].values() if e["raw_mentions"] == ["Paris"]]
    assert (paris["type"], paris["mention_count"]) == ("PLACE", 2)


@pytest.mark.parametrize(
    "content,labels",
    [
        ("La nuit de Noël tomba. Noël approchait.", [("Noël", "MISC"), ("Noël", "MISC")]),
        ("Noël Lescripvain entra. La nuit de Noël tomba.", [("Noël Lescripvain", "PER"), ("Noël", "MISC")]),
        ("Olivier le Diable entra. Diable de cyclope!", [("Olivier le Diable", "PER"), ("Diable", "MISC")]),
    ],
)
def test_other_misc_spans_stay_dropped(content, labels):
    assert "Noël" not in _labeled_types(content, labels)
    assert "Diable" not in _labeled_types(content, labels)


@pytest.mark.parametrize("marker", ["N.D.T.", "N.d.T.", "NdT"])
def test_a_translators_note_marker_is_no_entity(marker):
    content = f"Carnicero : boucher ({marker}) Petit d'une bête fauve ({marker})"
    assert marker not in _labeled_types(content, [(marker, "LOC"), (marker, "LOC")])


@requires_fr_lg
def test_breville_is_a_person_with_the_real_french_model():
    """STU-780: Boule de Suif's own sentences, through the model that mistyped them."""
    nlp = spacy.load("fr_core_news_lg")
    chapters = [{"id": "ch01", "content": (
        "Le comte et la comtesse de Bréville, ainsi que M. et Mme Carré-Lamadon souffrirent ce supplice. "
        "Mmes de Bréville et Carré-Lamadon, qui avaient un grand savoir-vivre, se firent gracieuses. "
        "La fortune des Bréville, toute en biens-fonds, atteignait cinq cent mille livres."
    )}]
    types = _types(extract_entities(chapters, nlp, cue_words=_load_cue_words("fr")))
    assert types.get("Bréville") == "PERSON"


# --- non-group FACTIONs (STU-2254) ---

@pytest.fixture()
def faction_nlp(nlp):
    """en_core_web_sm for the parse; NORP stands in for spaCy's guess, FACTION for GLiNER's."""
    nlp = spacy.load("en_core_web_sm")
    ruler = nlp.add_pipe("entity_ruler", config={"overwrite_ents": True})
    ruler.add_patterns(
        [{"label": "NORP", "pattern": w} for w in ("Stormlight", "Vorin", "Manaline", "Easterners", "Parshendi")]
        + [{"label": "FACTION", "pattern": w} for w in ("People", "Twins", "Varden", "Urgals", "Elves", "Dwarves")]
    )
    return nlp


def _faction_types(nlp, content):
    result = extract_entities([{"id": "ch01", "content": content}], nlp, cue_words=_load_cue_words("en"))
    return {m: t for m, t in _types(result).items() if t == "FACTION"}


def test_word_naming_people_but_no_group_is_not_a_faction(faction_nlp):
    content = "People murmured quietly. The Twins watched Eragon. The Twins were angry."
    assert _faction_types(faction_nlp, content) == {}


def test_norp_never_read_as_plural_is_not_a_faction(faction_nlp):
    content = (
        "Stormlight glowed in the sphere. The lamps held Stormlight. "
        "Vorin women wore gloves. He studied Vorin theology. "
        "He read Placini, Manaline and Yustara. Manaline wrote well."
    )
    assert _faction_types(faction_nlp, content) == {}


def test_norp_read_as_plural_stays_a_faction(faction_nlp):
    content = (
        "The Easterners walked on stone. The Easterners were proud. "
        "The Parshendi were fierce. The Parshendi have attacked."
    )
    assert _faction_types(faction_nlp, content) == {"Easterners": "FACTION", "Parshendi": "FACTION"}


def test_named_groups_stay_factions(faction_nlp):
    content = "The Varden fought the Urgals. Elves are strong. Dwarves dig tunnels."
    assert _faction_types(faction_nlp, content) == {
        "Varden": "FACTION", "Urgals": "FACTION", "Elves": "FACTION", "Dwarves": "FACTION",
    }


# --- bare rank attribution (STU-2295) ---

RANK_CUES = {"ranks": frozenset({"king", "princess"}), "determiners": frozenset({"the"})}


def _person(surface: str, chapters: dict[str, tuple[str, list[str]]]) -> dict:
    """A PERSON entry whose spans sit at each ``(text, anchors)`` anchor of a chapter."""
    spans = {
        cid: [{"surface": surface, "start": text.index(a), "end": text.index(a) + len(surface)}
              for a in anchors]
        for cid, (text, anchors) in chapters.items()
    }
    return {
        "type": "PERSON",
        "raw_mentions": [surface],
        "first_seen": next(iter(chapters)),
        "mention_count": sum(len(v) for v in spans.values()),
        "mentions_by_chapter": {cid: [f"{cid} ctx {i}" for i in range(len(v))] for cid, v in spans.items()},
        "mention_spans_by_chapter": spans,
    }


def test_bare_rank_goes_to_the_one_holder_in_its_paragraph():
    text = "The Nome King laughed.\n\nThe King sat on his throne."
    entities = {
        "e1": _person("Nome King", {"c1": (text, ["Nome King"])}),
        "e2": _person("King", {"c1": (text, ["King sat"])}),
    }
    _attribute_bare_ranks(entities, [{"id": "c1", "content": text}], RANK_CUES)
    assert "e2" not in entities
    assert entities["e1"]["mention_count"] == 2
    assert [s["start"] for s in entities["e1"]["mention_spans_by_chapter"]["c1"]] == [
        text.index("Nome King"), text.index("King sat"),
    ]


def test_bare_rank_with_two_holders_in_scope_is_dropped():
    text = "The Nome King met King Evoldo.\n\nThe King was angry."
    entities = {
        "e1": _person("Nome King", {"c1": (text, ["Nome King"])}),
        "e2": _person("King Evoldo", {"c1": (text, ["King Evoldo"])}),
        "e3": _person("King", {"c1": (text, ["King was"])}),
    }
    _attribute_bare_ranks(entities, [{"id": "c1", "content": text}], RANK_CUES)
    assert "e3" not in entities
    assert entities["e1"]["mention_count"] == 1
    assert entities["e2"]["mention_count"] == 1


def test_bare_rank_with_no_holder_named_before_it_stays():
    first = "The Princess of the Mangaboos spoke."
    later = "The Princess bowed.\n\nPrincess Ozma waved.\n\nThe Princess smiled."
    entities = {
        "e1": _person("Princess Ozma", {"c2": (later, ["Princess Ozma"])}),
        "e2": _person("Princess", {"c1": (first, ["Princess of"]),
                                   "c2": (later, ["Princess bowed", "Princess smiled"])}),
    }
    _attribute_bare_ranks(
        entities,
        [{"id": "c1", "content": first}, {"id": "c2", "content": later}],
        RANK_CUES,
    )
    assert entities["e2"]["mention_count"] == 2
    assert entities["e2"]["mentions_by_chapter"] == {"c1": ["c1 ctx 0"], "c2": ["c2 ctx 0"]}
    assert entities["e1"]["mention_count"] == 2


def test_bare_rank_without_any_named_holder_is_untouched():
    text = "The Princess of the Mangaboos spoke. The Princess left."
    entities = {"e1": _person("Princess", {"c1": (text, ["Princess of", "Princess left"])})}
    expected = {"e1": dict(entities["e1"])}
    _attribute_bare_ranks(entities, [{"id": "c1", "content": text}], RANK_CUES)
    assert entities == expected
