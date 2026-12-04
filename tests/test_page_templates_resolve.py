from wiki_creator import page_templates as pt


def test_resolve_person_principal_includes_all_tiers():
    rt = pt.resolve_template("PERSON", "principal")
    tokens = [s.token for s in rt.sections()]
    assert "biography" in tokens
    assert "personality" in tokens
    assert "references" in tokens


def test_resolve_person_figurant_is_minimal():
    rt = pt.resolve_template("PERSON", "figurant")
    section_tokens = [s.token for s in rt.sections()]
    assert "biography" in section_tokens
    assert "references" in section_tokens   # references is MIN at every tier
    assert "personality" not in section_tokens  # starts at secondary
    info_tokens = [s.token for s in rt.infobox()]
    assert "nom" in info_tokens
    assert "species" not in info_tokens  # species starts at secondary


def test_resolve_unknown_type_returns_empty():
    rt = pt.resolve_template("MONSTER", "principal")
    assert rt.slots == ()


def test_resolve_person_narrative_role_secondary_and_principal_only():
    """STU-479 (SP1): the 'Rôle dans le récit' arc section (Event Layer, SP0)
    is OPT for PERSON at secondary/principal — figurants stay minimal."""
    for importance in ("secondary", "principal"):
        rt = pt.resolve_template("PERSON", importance)
        assert "narrative_role" in [s.token for s in rt.sections()]
    figurant = pt.resolve_template("PERSON", "figurant")
    assert "narrative_role" not in [s.token for s in figurant.sections()]


def test_resolve_secondary_gets_descriptive_sections():
    """STU-782: personality/physical/trivia/powers reach secondary PERSON pages,
    physical/trivia secondary PLACE pages; figurants stay minimal."""
    cases = {"PERSON": ("personality", "physical", "powers", "trivia"),
             "PLACE": ("physical", "trivia")}
    for entity_type, wanted in cases.items():
        for importance in ("secondary", "principal"):
            tokens = [s.token for s in pt.resolve_template(entity_type, importance).sections()]
            assert set(wanted) <= set(tokens), (entity_type, importance)
        figurant = [s.token for s in pt.resolve_template(entity_type, "figurant").sections()]
        assert not set(wanted) & set(figurant), entity_type


def test_resolve_person_powers_stays_genre_gated():
    powers = next(s for s in pt.resolve_template("PERSON", "secondary").sections()
                  if s.token == "powers")
    assert powers.genre_gated


def test_resolve_person_backstory_secondary_and_principal_only():
    """STU-493: the 'Avant les événements du livre' flashback section is OPT for
    PERSON at secondary/principal — figurants stay minimal."""
    for importance in ("secondary", "principal"):
        rt = pt.resolve_template("PERSON", importance)
        assert "backstory" in [s.token for s in rt.sections()]
    figurant = pt.resolve_template("PERSON", "figurant")
    assert "backstory" not in [s.token for s in figurant.sections()]


def test_resolve_place_events_available_at_every_tier():
    """STU-480 (SP2): the 'événements' section (Event Layer, SP0) is OPT for
    PLACE at all tiers — even a figurant place can host a narratively
    important event."""
    for importance in ("figurant", "secondary", "principal"):
        rt = pt.resolve_template("PLACE", importance)
        tokens = [s.token for s in rt.sections()]
        assert "events" in tokens
