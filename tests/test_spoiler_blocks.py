from wiki_creator.spoiler_blocks import (
    citation_ref,
    gate_infobox_spoilers,
    inject_relationship_index,
    relationship_index_lines,
    spoiler_collapse_after,
    wrap_collapsible,
    wrap_relation_collapsibles,
)

BODY = (
    "== Biographie ==\n\nNé au chapitre 1.\n\n"
    "== Pouvoirs ==\n\nRévélés plus tard."
)


def test_gate_infobox_collapses_status_and_death():
    fields = {"nom": "Brom", "status": "Décédé", "death": "Tué par Durza à Farthen Dûr"}
    out = gate_infobox_spoilers(fields, lang="fr")
    # identity fields untouched
    assert out["nom"] == "Brom"
    # status + death wrapped in an inline collapsible, value preserved inside
    for token in ("status", "death"):
        assert out[token].startswith('<span class="mw-collapsible mw-collapsed"')
        assert 'data-expandtext="Spoiler — révéler"' in out[token]
        assert 'data-collapsetext="Masquer"' in out[token]
    assert "Décédé</span>" in out["status"]
    assert "Tué par Durza à Farthen Dûr</span>" in out["death"]


def test_gate_infobox_leaves_unknown_status_open():
    out = gate_infobox_spoilers({"status": "Inconnu"}, lang="fr")
    assert out["status"] == "Inconnu"  # unknown is not a spoiler


def test_gate_infobox_gates_alive_status():
    out = gate_infobox_spoilers({"status": "Vivant"}, lang="fr")
    assert out["status"].startswith('<span class="mw-collapsible mw-collapsed"')
    assert "Vivant</span>" in out["status"]


def test_gate_infobox_absent_tokens_are_noop():
    fields = {"nom": "Nehemia", "alias": "Neith"}
    assert gate_infobox_spoilers(fields, lang="fr") == fields


def test_wrap_gates_block_above_threshold():
    units = [
        {"section": "biography", "revealed_at_chapter": 1},
        {"section": "powers", "revealed_at_chapter": 20},
    ]
    out = wrap_collapsible(BODY, units, collapse_after=5, lang="fr")
    # biography (ch.1 <= 5) stays open
    assert '== Biographie ==\n\nNé au chapitre 1.' in out
    assert 'Biographie ==\n\nNé' in out and 'mw-collapsible' in out
    # powers (ch.20 > 5) is wrapped, expand text names the chapter
    assert 'data-expandtext="Chapitre 20 — révéler"' in out
    assert '<div class="mw-collapsible mw-collapsed"' in out
    assert '</div>' in out


def test_wrap_none_and_unmatched_left_open():
    units = [{"section": "biography", "revealed_at_chapter": None}]
    out = wrap_collapsible(BODY, units, collapse_after=5, lang="fr")
    assert "mw-collapsible" not in out  # None chapter + unmatched Pouvoirs → untouched
    assert out == BODY


def test_wrap_threshold_boundary_is_strict():
    units = [{"section": "biography", "revealed_at_chapter": 5}]
    out = wrap_collapsible(BODY, units, collapse_after=5, lang="fr")
    assert "mw-collapsible" not in out  # exactly == threshold stays open


def _entity():
    return {
        "canonical_name": "Celaena Sardothien",
        "aliases": ["Lillian Gordaina"],
        "relationships": [
            {"entity_a": "Celaena Sardothien", "entity_b": "Chaol",
             "relationship_type": "amoureux", "chapters": [1, 55]},
            {"entity_a": "Cain", "entity_b": "Celaena Sardothien",
             "relationship_type": "antagoniste", "chapters": [7]},
            {"entity_a": "Celaena Sardothien", "entity_b": "Ghost",
             "relationship_type": None, "chapters": [3]},
            {"entity_a": "Celaena Sardothien", "entity_b": "NoChap",
             "relationship_type": "ami", "chapters": []},
        ],
    }


def test_relationship_index_lines_content_and_order():
    # The fixture carries pre-STU-477 French strings: they resolve through the enum's
    # `legacy` map and render as the localized label, so old artifacts stay readable.
    lines = relationship_index_lines(_entity(), lang="fr")
    # untyped (Ghost) and chapter-less (NoChap) excluded
    assert lines == [
        "* [[Cain]] — Ennemi (ch.7)",               # legacy "antagoniste" renders in the new word
        "* [[Chaol]] — Amoureux (ch.1→ch.55)",      # reveal ch.1
    ]


def test_relationship_index_lines_do_not_link_an_entity_without_a_page():
    # STU-2293: Evanna falls under the page threshold, so a link to her is dead.
    entity = {
        "canonical_name": "Queen",
        "relationships": [
            {"entity_a": "Queen", "entity_b": "Evanna", "relationship_type": "family",
             "chapters": [16], "other_paged": False},
            {"entity_a": "Queen", "entity_b": "Ozma", "relationship_type": "family",
             "chapters": [3], "other_paged": True},
        ],
    }
    assert relationship_index_lines(entity, lang="en") == [
        "* Evanna — Family (ch.16)",
        "* [[Ozma]] — Family (ch.3)",
    ]


def test_relationship_index_lines_localizes_canonical_token():
    entity = {
        "canonical_name": "Celaena",
        "relationships": [
            {"entity_a": "Celaena", "entity_b": "Chaol",
             "relationship_type": "strained_friendship", "chapters": [1]},
        ],
    }
    assert relationship_index_lines(entity, lang="fr") == ["* [[Chaol]] — Amitié tendue (ch.1)"]
    assert relationship_index_lines(entity, lang="en") == ["* [[Chaol]] — Strained friendship (ch.1)"]


def test_citation_ref_grounds_book_and_chapter():
    assert citation_ref("The Hobbit", 3, lang="en") == "<ref>The Hobbit, chapter 3</ref>"
    assert citation_ref("Le Hobbit", 3, lang="fr") == "<ref>Le Hobbit, chapitre 3</ref>"


def test_relationship_index_lines_cite_first_reveal_chapter_when_book_title_given():
    # STU-656: a book_title attaches a <ref> per line, grounded in the relation's
    # first-reveal chapter (the span's low end), not the last.
    lines = relationship_index_lines(_entity(), lang="fr", book_title="Throne of Glass")
    assert lines == [
        "* [[Cain]] — Ennemi (ch.7)<ref>Throne of Glass, chapitre 7</ref>",
        "* [[Chaol]] — Amoureux (ch.1→ch.55)<ref>Throne of Glass, chapitre 1</ref>",
    ]


def test_relationship_index_lines_no_ref_without_book_title():
    assert all("<ref>" not in line for line in relationship_index_lines(_entity(), lang="fr"))


def test_relationship_index_lines_drops_unbucketed_types():
    # STU-664: the dated index scopes to the infobox buckets — a weak acquaintance,
    # an employment, or a bare "other" is dropped from the index (stays in prose).
    entity = {
        "canonical_name": "Celaena",
        "relationships": [
            {"entity_a": "Celaena", "entity_b": "Kaltain",
             "relationship_type": "acquaintance", "chapters": [2]},
            {"entity_a": "Celaena", "entity_b": "The King",
             "relationship_type": "employment", "chapters": [4]},
            {"entity_a": "Celaena", "entity_b": "Nehemia",
             "relationship_type": "friend", "chapters": [3]},
        ],
    }
    assert relationship_index_lines(entity, lang="en") == ["* [[Nehemia]] — Friend (ch.3)"]


def test_relationship_index_lines_empty_when_no_typed():
    assert relationship_index_lines({"canonical_name": "X", "relationships": []}, lang="fr") == []


def test_relationship_index_lines_excludes_null_sentinel():
    """The classifier's literal ``"null"`` string must not surface (STU-501)."""
    entity = {
        "canonical_name": "Celaena Sardothien",
        "relationships": [
            {"entity_a": "Celaena Sardothien", "entity_b": "King of Adarlan",
             "relationship_type": "null", "chapters": [10, 52]},
        ],
    }
    assert relationship_index_lines(entity, lang="fr") == []


REL_BODY = "== Biographie ==\n\nBio.\n\n== Relations ==\n\nProse FR.\n"


def test_inject_appends_index_under_relations():
    out = inject_relationship_index(REL_BODY, ["* [[Chaol]] — amoureux (ch.1→ch.55)"], lang="fr")
    assert "Prose FR." in out
    assert "''Évolution :''" in out
    assert "* [[Chaol]] — amoureux (ch.1→ch.55)" in out
    # index sits inside the Relations section, not after Biographie
    assert out.index("Évolution") > out.index("Relations")
    assert out.index("Évolution") > out.index("Bio.")


def test_inject_noop_without_relations_or_lines():
    assert inject_relationship_index("== Biographie ==\n\nBio.", ["* x"], lang="fr") == "== Biographie ==\n\nBio."
    assert inject_relationship_index(REL_BODY, [], lang="fr") == REL_BODY


def test_spoiler_collapse_after_reads_config():
    assert spoiler_collapse_after({"generation": {"spoiler": {"collapse_after_chapter": 3}}}) == 3
    assert spoiler_collapse_after({}) is None
    assert spoiler_collapse_after({"generation": {}}) is None


_REL_BODY = (
    "== Relations ==\n\n"
    "=== [[Celaena]] ===\n\nProse arc jusqu'à la fin.\n\n"
    "=== [[Cain]] ===\n\nRival de la compétition.\n\n"
    "== Anecdotes ==\n\nFait divers.\n"
)


def test_wrap_relation_gates_subsection_above_threshold():
    units = [{"name": "Celaena", "revealed_at_chapter": 55},
             {"name": "Cain", "revealed_at_chapter": 2}]
    out = wrap_relation_collapsibles(_REL_BODY, units, collapse_after=3, lang="fr")
    # Celaena (55 > 3) wrapped; Cain (2 <= 3) not
    assert 'data-expandtext="Chapitre 55 — révéler"' in out
    assert out.count("mw-collapsible") == 1
    assert "=== [[Cain]] ===" in out.split("mw-collapsible")[0] or "Cain" in out
    # Anecdotes (outside Relations) never wrapped
    assert "Fait divers." in out
    assert out.index("Fait divers.") > out.index("mw-collapsible")


def test_wrap_relation_boundary_is_strict():
    units = [{"name": "Celaena", "revealed_at_chapter": 3}]
    out = wrap_relation_collapsibles(_REL_BODY, units, collapse_after=3, lang="fr")
    assert "mw-collapsible" not in out


def test_wrap_relation_unmatched_and_none_left_open():
    units = [{"name": "Celaena", "revealed_at_chapter": None},
             {"name": "Ghost", "revealed_at_chapter": 99}]
    out = wrap_relation_collapsibles(_REL_BODY, units, collapse_after=3, lang="fr")
    assert "mw-collapsible" not in out


def test_per_relation_prose_enabled_reads_flag():
    from wiki_creator.spoiler_blocks import per_relation_prose_enabled

    cfg = {"generation": {"relations": {"per_relation_prose": True}}}
    assert per_relation_prose_enabled(cfg) is True


def test_per_relation_prose_enabled_defaults_false():
    from wiki_creator.spoiler_blocks import per_relation_prose_enabled

    assert per_relation_prose_enabled({}) is False
    assert per_relation_prose_enabled({"generation": {}}) is False
