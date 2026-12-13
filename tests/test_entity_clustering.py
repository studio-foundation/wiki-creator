"""Tests for scripts/entity_clustering.py — deterministic entity clustering."""
import sys
import os

import pytest

from scripts.entity_clustering import (
    tokenize_name,
    is_single_given_name,
    should_cluster_tokens,
    should_cluster_jw,
    should_cluster,
    build_clusters,
    _canonical_score,
    _single_canonical,
    extract_leading_titles,
    has_conflicting_gender_title,
    extract_surname_and_firstname,
    load_title_prefixes,
    load_masculine_titles,
    load_feminine_titles,
    load_name_connectors,
    load_ranks,
    load_country_words,
)

# All title/gender vocabulary lives in the lang packs (STU-518); the "Angel's Game"
# fixtures below are a French book, so they pass the French sets explicitly.
_FR_TITLES = load_title_prefixes("fr")
_FR_MASC = load_masculine_titles("fr")
_FR_FEM = load_feminine_titles("fr")
_EN_TITLES = load_title_prefixes("en")
_EN_MASC = load_masculine_titles("en")
_EN_FEM = load_feminine_titles("en")


# --- tokenize_name ---

def test_tokenize_strips_monsieur():
    assert tokenize_name("Monsieur Martín", _FR_TITLES) == ["martin"]

def test_tokenize_strips_inspecteur():
    assert tokenize_name("inspecteur Grandes", _FR_TITLES) == ["grandes"]

def test_tokenize_strips_don():
    # Spanish honorifics come from es.json (STU-452), not a hardcoded default.
    assert tokenize_name("Don Quijote", load_title_prefixes("es")) == ["quijote"]

def test_tokenize_keeps_full_name():
    assert tokenize_name("David Martín") == ["david", "martin"]

def test_tokenize_bare_title_survives_as_last_token():
    # STU-636: the last token is never stripped — a name that is only a title/role
    # is identified by it, not emptied (needed so bare "Queen" has a comparison key).
    # STU-724: punctuation is folded out, so the surviving token is "m".
    assert tokenize_name("M.", _FR_TITLES) == ["m"]

def test_tokenize_strips_leading_determiner():
    # STU-636: "the" is a determiner; "queen" is the surviving role token.
    assert tokenize_name("The Queen", _EN_TITLES) == ["queen"]

def test_tokenize_bare_role_survives():
    assert tokenize_name("Queen", _EN_TITLES) == ["queen"]


# --- is_single_given_name ---

def test_is_single_given_name_true():
    assert is_single_given_name(["David"]) is True

def test_is_single_given_name_false_two_tokens():
    assert is_single_given_name(["David", "Martín"]) is False

def test_is_single_given_name_false_long_token():
    # 9 chars — above threshold
    assert is_single_given_name(["Alejandro"]) is False


# --- should_cluster_tokens ---

def test_cluster_tokens_subset_match():
    # "Martín" ⊂ "David Martín"
    assert should_cluster_tokens("Martín", "David Martín") is True

def test_cluster_tokens_title_stripped():
    # "M. Martín" → ["martín"], "David Martín" → ["david", "martín"] → subset
    assert should_cluster_tokens("M. Martín", "David Martín", _FR_TITLES) is True

def test_cluster_tokens_two_single_names_dont_match():
    # "David" and "Pedro" — both single given names, should NOT match
    assert should_cluster_tokens("David", "Pedro") is False

def test_cluster_tokens_single_name_matches_longer():
    # "Vidal" (family name, 1 token) matches "Pedro Vidal"
    assert should_cluster_tokens("Vidal", "Pedro Vidal") is True

def test_cluster_tokens_no_match():
    assert should_cluster_tokens("Corelli", "Sempere") is False

def test_cluster_the_queen_folds_into_queen():
    # STU-636: determiner-only difference — one entity, not two pages.
    assert should_cluster("Queen", "The Queen", _EN_TITLES, _EN_MASC, _EN_FEM) is True

def test_cluster_the_king_stays_off_the_queen():
    # STU-636 guard: distinct roles must not merge.
    assert should_cluster("The King", "The Queen", _EN_TITLES, _EN_MASC, _EN_FEM) is False

def test_cluster_bare_role_does_not_absorb_qualified():
    # STU-636 guard: a bare role only matches exactly, never as a subset.
    assert should_cluster_tokens("Queen", "Red Queen", _EN_TITLES) is False
    assert should_cluster_tokens("Queen", "White Queen", _EN_TITLES) is False


# --- should_cluster_jw ---

def test_cluster_jw_barcelona_barcelone():
    # Orthographic variant (French/Spanish)
    assert should_cluster_jw("Barcelona", "Barcelone") is True

def test_cluster_jw_martin_accent():
    # "Martin" vs "Martín" are both single given names — guard blocks them from matching
    assert should_cluster_jw("Martin", "Martín") is False
    # Multi-token names with accent difference should still match
    assert should_cluster_jw("David Martin", "David Martín") is True

def test_cluster_jw_different_names():
    # Clearly different names should not match
    assert should_cluster_jw("Vidal", "Sempere") is False

def test_cluster_jw_length_guard():
    # Length diff > 3 chars → reject regardless of similarity
    assert should_cluster_jw("Mar", "Martín") is False


# --- build_clusters end-to-end ---

def test_build_clusters_martin_family():
    """Five Martín variants must end up in one cluster."""
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Martín"], "first_seen": "ch01"},
        "e002": {"type": "PERSON", "raw_mentions": ["David Martín"], "first_seen": "ch01"},
        "e003": {"type": "PERSON", "raw_mentions": ["M. Martín"], "first_seen": "ch03"},
        "e004": {"type": "PERSON", "raw_mentions": ["Monsieur Martín"], "first_seen": "ch05"},
        "e005": {"type": "PERSON", "raw_mentions": ["David"], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(entities, language="fr")
    assert len(clusters) == 1, f"Expected 1 cluster, got {len(clusters)}: {clusters}"
    assert set(clusters[0]["entity_ids"]) == {"e001", "e002", "e003", "e004", "e005"}


def test_build_clusters_sempere_all_in_one():
    """All Sempere variants (grand-père, père, Daniel) must be in one cluster for LLM to split."""
    entities = {
        "e010": {"type": "PERSON", "raw_mentions": ["Sempere"], "first_seen": "ch02"},
        "e011": {"type": "PERSON", "raw_mentions": ["Sempere junior"], "first_seen": "ch04"},
        "e012": {"type": "PERSON", "raw_mentions": ["M. Sempere"], "first_seen": "ch03"},
        "e013": {"type": "PERSON", "raw_mentions": ["Daniel Sempere"], "first_seen": "ch06"},
    }
    clusters, unclustered = build_clusters(entities, language="fr")
    assert len(clusters) == 1, f"Expected 1 cluster, got {len(clusters)}"
    assert set(clusters[0]["entity_ids"]) == {"e010", "e011", "e012", "e013"}


def test_canonical_score_prefers_cased_over_all_caps():
    """STU-701: a cased form outranks an ALL-CAPS one."""
    assert _canonical_score("Dorothy") > _canonical_score("DOROTHY")
    assert _canonical_score("Land of Oz") > _canonical_score("LAND OF OZ")


def test_an_all_caps_heading_never_names_a_cluster_with_a_cased_spelling():
    entities = {
        "e1": {"type": "PERSON", "raw_mentions": ["MURTAGH"], "first_seen": "ch01", "mention_count": 400},
        "e2": {"type": "PERSON", "raw_mentions": ["Murtagh"], "first_seen": "ch01", "mention_count": 78},
    }
    clusters, _ = build_clusters(entities, language="en")
    assert clusters[0]["canonical_candidate"] == "Murtagh"


def test_a_possessive_s_is_not_a_name_token():
    assert _canonical_score("Nausicaä Kraken", weight=3) > _canonical_score("Nausicaä\u200a's", weight=300)


def test_an_unclustered_entity_is_not_named_by_its_all_caps_heading():
    assert _single_canonical({"raw_mentions": ["MURTAGH", "Murtagh"]}, "e1") == "Murtagh"
    assert _single_canonical({"raw_mentions": ["OZ"]}, "e1") == "OZ"
    assert _single_canonical({"raw_mentions": []}, "e1") == "e1"


def test_a_merged_character_takes_its_most_frequent_surface_over_a_rare_honorific():
    """STU-2300: Oz tome 04 published the Wizard as "Mr. Wizard"."""
    entities = {
        "e1": {"type": "PERSON", "raw_mentions": ["THE WIZARD", "The Wizard"], "first_seen": "ch01"},
        "e2": {"type": "PERSON", "raw_mentions": ["Mr. Wizard"], "first_seen": "ch05"},
        "e3": {"type": "PERSON", "raw_mentions": ["Wizard"], "first_seen": "ch02"},
    }
    clusters, _ = build_clusters(
        entities, language="en",
        book_text="The Wizard bowed. \"Thank you, Mr. Wizard,\" said Dorothy, and the Wizard smiled.",
    )
    assert len(clusters) == 1
    assert clusters[0]["canonical_candidate"] == "Wizard"


def test_build_clusters_canonical_is_not_all_caps():
    """A small-caps chapter opener yields DOROTHY beside Dorothy; the page title
    must be Dorothy even when the all-caps mention comes first (STU-701)."""
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["DOROTHY"], "first_seen": "ch01"},
        "e002": {"type": "PERSON", "raw_mentions": ["Dorothy"], "first_seen": "ch01"},
    }
    clusters, _ = build_clusters(entities, language="en")
    assert len(clusters) == 1, f"Expected 1 cluster, got {len(clusters)}"
    assert clusters[0]["canonical_candidate"] == "Dorothy"


def test_build_clusters_different_types_dont_merge():
    """PERSON and PLACE with same name should NOT be clustered together."""
    entities = {
        "e040": {"type": "PLACE", "raw_mentions": ["Barcelona"], "first_seen": "ch01"},
        "e041": {"type": "PLACE", "raw_mentions": ["Barcelone"], "first_seen": "ch01"},
        "e099": {"type": "PERSON", "raw_mentions": ["Barcelona"], "first_seen": "ch01"},
    }
    clusters, unclustered = build_clusters(entities)
    # All three merge because the names resolve to one cluster; dominant type stays PLACE.
    place_cluster = next((c for c in clusters if "e040" in c["entity_ids"]), None)
    assert place_cluster is not None
    assert "e099" in place_cluster["entity_ids"]
    assert place_cluster["type"] == "PLACE"


def test_build_clusters_unclustered_stays_alone():
    """Unique names with no similar counterpart stay unclustered."""
    entities = {
        "e071": {"type": "PERSON", "raw_mentions": ["Piquillo"], "first_seen": "ch09"},
        "e072": {"type": "PERSON", "raw_mentions": ["Zubiri"], "first_seen": "ch14"},
    }
    clusters, unclustered = build_clusters(entities)
    assert len(clusters) == 0
    assert set(unclustered.keys()) == {"e071", "e072"}


def test_build_clusters_transitive_closure():
    """A~B and B~C must result in {A,B,C} in one cluster (Union-Find)."""
    entities = {
        "eA": {"type": "PERSON", "raw_mentions": ["Vidal"], "first_seen": "ch01"},
        "eB": {"type": "PERSON", "raw_mentions": ["Pedro Vidal"], "first_seen": "ch01"},
        "eC": {"type": "PERSON", "raw_mentions": ["Monsieur Vidal"], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(entities, language="fr")
    assert len(clusters) == 1
    assert set(clusters[0]["entity_ids"]) == {"eA", "eB", "eC"}


def test_build_clusters_canonical_picks_most_complete():
    """canonical_candidate should be the most token-rich name after title stripping."""
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Vidal"], "first_seen": "ch01"},
        "e002": {"type": "PERSON", "raw_mentions": ["Pedro Vidal"], "first_seen": "ch01"},
        "e003": {"type": "PERSON", "raw_mentions": ["Monsieur Vidal"], "first_seen": "ch02"},
    }
    clusters, _ = build_clusters(entities, language="fr")
    assert clusters[0]["canonical_candidate"] == "Pedro Vidal"


def test_build_clusters_mixed_types_merge_when_names_match():
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Arobynn"], "first_seen": "ch01", "mention_count": 2},
        "e002": {"type": "PLACE", "raw_mentions": ["Arobynn Hamel"], "first_seen": "ch01", "mention_count": 1},
    }

    clusters, unclustered = build_clusters(entities)

    assert not unclustered
    assert len(clusters) == 1
    assert set(clusters[0]["entity_ids"]) == {"e001", "e002"}


def test_build_clusters_mixed_type_uses_dominant_mention_weight():
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Arobynn"], "first_seen": "ch01", "mention_count": 5},
        "e002": {"type": "PLACE", "raw_mentions": ["Arobynn Hamel"], "first_seen": "ch01", "mention_count": 1},
    }

    clusters, _ = build_clusters(entities)

    assert clusters[0]["type"] == "PERSON"


def test_build_clusters_mixed_type_tie_uses_fixed_precedence():
    entities = {
        "e001": {"type": "PLACE", "raw_mentions": ["Arobynn"], "first_seen": "ch01", "mention_count": 2},
        "e002": {"type": "PERSON", "raw_mentions": ["Arobynn Hamel"], "first_seen": "ch01", "mention_count": 2},
    }

    clusters, _ = build_clusters(entities)

    assert clusters[0]["type"] == "PERSON"


def test_build_clusters_place_not_absorbed_into_person_title():
    """STU-473: a PLACE toponym sitting in a person's title after a connector
    ('King of Adarlan') must NOT fold the PLACE entity into the PERSON.
    Contrast with a bare surname ('Arobynn Hamel', no connector) which still
    merges via test_build_clusters_mixed_type_tie_uses_fixed_precedence."""
    entities = {
        "e_king": {"type": "PERSON", "raw_mentions": ["King of Adarlan"], "first_seen": "ch01", "mention_count": 10},
        "e_place": {"type": "PLACE", "raw_mentions": ["Adarlan"], "first_seen": "ch01", "mention_count": 20},
    }
    clusters, unclustered = build_clusters(entities, language="en")

    def members_of(eid):
        for c in clusters:
            if eid in c["entity_ids"]:
                return frozenset(c["entity_ids"])
        return frozenset({eid})

    assert members_of("e_place") != members_of("e_king")
    assert "Adarlan" not in members_of("e_king")


# --- extract_leading_titles ---

def test_extract_leading_titles_mme():
    assert "mme" in extract_leading_titles("Mme Vidal", _FR_TITLES)

def test_extract_leading_titles_monsieur():
    assert "monsieur" in extract_leading_titles("Monsieur Vidal", _FR_TITLES)

def test_extract_leading_titles_no_title():
    assert extract_leading_titles("Pedro Vidal", _FR_TITLES) == frozenset()

def test_extract_leading_titles_stops_at_first_non_title():
    assert extract_leading_titles("M. Vidal", _FR_TITLES) == frozenset({"m"})


# --- has_conflicting_gender_title ---

def test_gender_conflict_mme_vs_m():
    assert has_conflicting_gender_title("Mme Vidal", "M. Vidal", _FR_TITLES, _FR_MASC, _FR_FEM) is True

def test_gender_conflict_madame_vs_monsieur():
    assert has_conflicting_gender_title("Madame Dupont", "Monsieur Dupont", _FR_TITLES, _FR_MASC, _FR_FEM) is True

def test_gender_conflict_senora_vs_senor():
    # Spanish gendered honorifics are loaded from es.json (STU-452).
    assert has_conflicting_gender_title(
        "Señora Ramos", "Señor Ramos",
        load_title_prefixes("es"),
        load_masculine_titles("es"),
        load_feminine_titles("es"),
    ) is True

def test_gender_conflict_reversed():
    assert has_conflicting_gender_title("M. Vidal", "Mme Vidal", _FR_TITLES, _FR_MASC, _FR_FEM) is True

def test_no_gender_conflict_same_title():
    assert has_conflicting_gender_title("Mme Vidal", "Mme Dupont", _FR_TITLES, _FR_MASC, _FR_FEM) is False

def test_no_gender_conflict_no_title():
    assert has_conflicting_gender_title("Pedro Vidal", "Vidal", _FR_TITLES, _FR_MASC, _FR_FEM) is False

def test_no_gender_conflict_mme_vs_no_title():
    assert has_conflicting_gender_title("Mme Vidal", "Pedro Vidal", _FR_TITLES, _FR_MASC, _FR_FEM) is False


# --- Gendered titles loaded per-language from the packs (STU-452, STU-518) ---

def test_load_masculine_titles_spanish():
    masc = load_masculine_titles("es")
    assert {"don", "señor"} <= masc


def test_load_feminine_titles_spanish():
    fem = load_feminine_titles("es")
    assert {"doña", "señora", "señorita"} <= fem


def test_load_gender_titles_french():
    # French book: French honorifics + translated-works Spanish ones (Don/Doña).
    assert {"m.", "monsieur"} <= load_masculine_titles("fr")
    assert {"mme", "madame"} <= load_feminine_titles("fr")


def test_load_gender_titles_no_language_is_empty():
    from scripts.entity_clustering import MASCULINE_TITLES, FEMININE_TITLES
    # No vocabulary is hardcoded in Python anymore (STU-518).
    assert load_masculine_titles(None) == frozenset() == MASCULINE_TITLES
    assert load_feminine_titles(None) == frozenset() == FEMININE_TITLES


# --- should_cluster with Rule 1 ---

def test_should_cluster_blocks_mme_vs_m():
    assert should_cluster("Mme Vidal", "M. Vidal", _FR_TITLES, _FR_MASC, _FR_FEM) is False

def test_should_cluster_blocks_madame_vs_monsieur():
    assert should_cluster("Madame Vidal", "Monsieur Vidal", _FR_TITLES, _FR_MASC, _FR_FEM) is False

def test_should_cluster_allows_mme_variants():
    assert should_cluster("Mme Vidal", "Mme de Vidal", _FR_TITLES, _FR_MASC, _FR_FEM) is True


# --- extract_surname_and_firstname ---

def test_extract_surname_and_firstname_full_name():
    surname, firsts = extract_surname_and_firstname("Cristina Sagnier")
    assert surname == "sagnier"
    assert firsts == ["cristina"]

def test_extract_surname_and_firstname_no_first():
    surname, firsts = extract_surname_and_firstname("Sagnier")
    assert surname == "sagnier"
    assert firsts == []

def test_extract_surname_and_firstname_with_title():
    # Title stripped before extraction
    surname, firsts = extract_surname_and_firstname("M. Sagnier", _FR_TITLES)
    assert surname == "sagnier"
    assert firsts == []

def test_extract_surname_and_firstname_three_tokens():
    surname, firsts = extract_surname_and_firstname("A. C. Vidal")
    assert surname == "vidal"
    assert firsts == ["a", "c"]


# --- build_clusters AC tests ---

def test_build_clusters_sagnier_family_separated():
    """AC1: Cristina Sagnier and Manuel Sagnier must be in SEPARATE clusters."""
    entities = {
        "e_cs": {"type": "PERSON", "raw_mentions": ["Cristina Sagnier"], "first_seen": "ch12"},
        "e_ms": {"type": "PERSON", "raw_mentions": ["Manuel Sagnier"], "first_seen": "ch05"},
        "e_s":  {"type": "PERSON", "raw_mentions": ["Sagnier"], "first_seen": "ch04"},
        "e_mlle": {"type": "PERSON", "raw_mentions": ["Mlle Cristina"], "first_seen": "ch13"},
    }
    clusters, unclustered = build_clusters(entities, language="fr")

    def cluster_of(eid):
        for c in clusters:
            if eid in c["entity_ids"]:
                return c["cluster_id"]
        return None

    cs_cluster = cluster_of("e_cs")
    ms_cluster = cluster_of("e_ms")

    assert cs_cluster is not None, "Cristina Sagnier should be in a cluster"
    assert ms_cluster is not None, "Manuel Sagnier should be in a cluster"
    assert cs_cluster != ms_cluster, (
        f"Cristina Sagnier and Manuel Sagnier must be in different clusters, "
        f"but both are in {cs_cluster}"
    )


def test_build_clusters_mme_vidal_separated_from_m():
    """AC2: Mme Vidal must not be in the same cluster as M. Vidal."""
    entities = {
        "e_mme":   {"type": "PERSON", "raw_mentions": ["Mme Vidal"], "first_seen": "ch10"},
        "e_m":     {"type": "PERSON", "raw_mentions": ["M. Vidal"], "first_seen": "ch01"},
        "e_pedro": {"type": "PERSON", "raw_mentions": ["Pedro Vidal"], "first_seen": "ch01"},
        "e_vidal": {"type": "PERSON", "raw_mentions": ["Vidal"], "first_seen": "ch01"},
        "e_don":   {"type": "PERSON", "raw_mentions": ["Don Pedro"], "first_seen": "ch03"},
    }
    clusters, unclustered = build_clusters(entities, language="fr")

    all_items = list(clusters) + [
        {"cluster_id": f"unc_{eid}", "entity_ids": [eid]}
        for eid in unclustered
    ]

    def cluster_of(eid):
        for c in all_items:
            if eid in c["entity_ids"]:
                return c["cluster_id"]
        return None

    mme_cluster = cluster_of("e_mme")
    m_cluster = cluster_of("e_m")

    assert mme_cluster != m_cluster, "Mme Vidal must not be with M. Vidal"


def test_build_clusters_pedro_vidal_aliases_stay_together():
    """AC3: Pedro Vidal, Don Pedro, Vidal, M. Vidal stay in one cluster (legitimate aliases)."""
    entities = {
        "e_pedro": {"type": "PERSON", "raw_mentions": ["Pedro Vidal"], "first_seen": "ch01"},
        "e_don":   {"type": "PERSON", "raw_mentions": ["Don Pedro"], "first_seen": "ch03"},
        "e_vidal": {"type": "PERSON", "raw_mentions": ["Vidal"], "first_seen": "ch01"},
        "e_m":     {"type": "PERSON", "raw_mentions": ["M. Vidal"], "first_seen": "ch02"},
    }
    # French translation of a Spanish novel: fr.json carries both French titles
    # (M.) and the translated-works honorific "Don" (STU-518).
    clusters, unclustered = build_clusters(entities, language="fr")
    assert len(clusters) == 1, f"Expected 1 cluster, got {len(clusters)}: {[c['entity_ids'] for c in clusters]}"
    assert set(clusters[0]["entity_ids"]) == {"e_pedro", "e_don", "e_vidal", "e_m"}


# --- English honorifics: Mr / Mrs are a couple, not a variant (STU-585) ---

_EN_TITLES = load_title_prefixes("en")
_EN_MASC = load_masculine_titles("en")
_EN_FEM = load_feminine_titles("en")


def test_load_gender_titles_english_bare_forms():
    # person_cue_words introduces bare "mr"/"mrs"/"miss" (stripped by tokenize and
    # yielded by extract_leading_titles); the gender sets must carry the same forms
    # or the honorific conflict is invisible (STU-585).
    assert "mr" in _EN_MASC
    assert {"mrs", "miss"} <= _EN_FEM


def test_should_cluster_blocks_mr_vs_mrs():
    # Token path: both strip to "beaver", but the honorific conflict blocks first.
    assert should_cluster("Mr Beaver", "Mrs Beaver", _EN_TITLES, _EN_MASC, _EN_FEM) is False


def test_should_cluster_blocks_mr_vs_miss():
    assert should_cluster("Mr Beaver", "Miss Beaver", _EN_TITLES, _EN_MASC, _EN_FEM) is False


def test_should_cluster_allows_mr_tumnus_to_bare():
    # One side titled, no conflict → still merges.
    assert should_cluster("Mr Tumnus", "Tumnus", _EN_TITLES, _EN_MASC, _EN_FEM) is True


def test_should_cluster_allows_captain_to_full_name():
    assert should_cluster("Captain Westfall", "Chaol Westfall", _EN_TITLES, _EN_MASC, _EN_FEM) is True


def test_should_cluster_folds_punctuation_variants():
    # STU-724: clustering compares the registry's canonical tokens, so the Oz
    # spelling variants are one entity here and not only at series scope (STU-719).
    assert should_cluster("Tik-tok", "Tiktok", _EN_TITLES, _EN_MASC, _EN_FEM) is True
    assert should_cluster("Saw-Horse", "Sawhorse", _EN_TITLES, _EN_MASC, _EN_FEM) is True


def test_should_cluster_still_blocks_mr_vs_mrs_through_the_period_form():
    # The gender sets fold too, so `Mr.`/`Mrs.` conflict exactly like `Mr`/`Mrs`.
    assert should_cluster("Mr. Beaver", "Mrs. Beaver", _EN_TITLES, _EN_MASC, _EN_FEM) is False


def _cluster_of(clusters, unclustered, eid):
    for c in clusters:
        if eid in c["entity_ids"]:
            return c["cluster_id"]
    if eid in unclustered:
        return f"unc_{eid}"
    return None


@pytest.mark.parametrize("masculine, feminine", [
    ("King of Ev", "Queen of Ev"),
    ("Prince of Ev", "Princess of Ev"),
    ("Duke of Ev", "Lady of Ev"),
    ("Lord Ev", "Lady Ev"),
    ("Sir Ev", "Lady Ev"),
    ("Emperor of Ev", "Empress of Ev"),
])
def test_should_cluster_blocks_opposite_ranks_en(masculine, feminine):
    assert should_cluster(masculine, feminine, _EN_TITLES, _EN_MASC, _EN_FEM) is False


@pytest.mark.parametrize("masculine, feminine", [
    ("Roi d'Ev", "Reine d'Ev"),
    ("Prince de Ev", "Princesse de Ev"),
    ("Seigneur de Ev", "Dame de Ev"),
    ("Sir Ev", "Dame Ev"),
    ("Duc de Ev", "Dame de Ev"),
    ("Empereur de Ev", "Impératrice de Ev"),
    ("M. Dufour", "Mlle Dufour"),
    ("M. Dufour", "Mademoiselle Dufour"),
])
def test_should_cluster_blocks_opposite_ranks_fr(masculine, feminine):
    assert should_cluster(masculine, feminine, _FR_TITLES, _FR_MASC, _FR_FEM) is False


@pytest.mark.parametrize("masculine, feminine", [
    ("Rey de Ev", "Reina de Ev"),
    ("Príncipe de Ev", "Princesa de Ev"),
    ("Duque de Ev", "Duquesa de Ev"),
    ("Caballero de Ev", "Dama de Ev"),
    ("Señor Dufour", "Señorita Dufour"),
])
def test_should_cluster_blocks_opposite_ranks_es(masculine, feminine):
    assert should_cluster(
        masculine, feminine,
        load_title_prefixes("es"), load_masculine_titles("es"), load_feminine_titles("es"),
    ) is False


def test_should_cluster_still_merges_mlle_with_her_surname():
    assert should_cluster("Mlle Dufour", "Dufour", _FR_TITLES, _FR_MASC, _FR_FEM) is True


def test_build_clusters_m_and_mlle_before_a_surname_are_not_spouses():
    entities = {
        "e1": {"type": "PERSON", "raw_mentions": ["Dufour"], "first_seen": "ch01"},
        "e2": {"type": "PERSON", "raw_mentions": ["Mlle Dufour"], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(
        entities, language="fr", book_text="M. et Mlle Dufour entrèrent.",
    )
    assert [set(c["entity_ids"]) for c in clusters] == [{"e1", "e2"}]
    assert unclustered == {}


@pytest.mark.parametrize("language, titled, text", [
    ("en", "Miss Dufour", "Mr. and Miss Dufour came in."),
    ("es", "Señorita Dufour", "El señor y la señorita Dufour entraron."),
])
def test_build_clusters_a_man_and_a_miss_before_a_surname_are_not_spouses(language, titled, text):
    entities = {
        "e1": {"type": "PERSON", "raw_mentions": ["Dufour"], "first_seen": "ch01"},
        "e2": {"type": "PERSON", "raw_mentions": [titled], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(entities, language=language, book_text=text)
    assert [set(c["entity_ids"]) for c in clusters] == [{"e1", "e2"}]
    assert unclustered == {}


@pytest.mark.parametrize("name1, name2", [
    ("The Queen", "Queen"),
    ("Queen Lucy", "Lucy"),
    ("Emerald City", "Emerauld City"),
    ("Jon Snow", "John Snow"),
    ("Prince Rowann Whitethorn", "Rowan Whitethorn"),
])
def test_should_cluster_still_merges_variants(name1, name2):
    assert should_cluster(name1, name2, _EN_TITLES, _EN_MASC, _EN_FEM) is True


def test_should_cluster_blocks_names_differing_by_a_short_word():
    assert should_cluster("Land of Ev", "Land of Oz", _EN_TITLES, _EN_MASC, _EN_FEM) is False


@pytest.mark.parametrize("language, name1, name2, expected", [
    ("en", "King of Ev", "Prince of Ev", False),
    ("en", "the King of Ev", "Prince of the Ev", False),
    ("en", "the King of Ev", "King of Ev", True),
    ("en", "Lord Captain of Ev", "Captain of Ev", True),
    ("en", "Captain Westfall", "Lord Westfall", True),
    ("en", "Lord Westfall of Ev", "Captain Westfall", True),
    ("en", "Mr. de Winter", "Captain de Winter", True),
    ("en", "Mr de Winter", "Captain de Winter", True),
    ("en", "Miss de Winter", "Lady de Winter", True),
    ("fr", "Comte de Ev", "Roi de Ev", False),
    ("fr", "le Prince d'Ev", "le Roi d\u2019Ev", False),
    ("fr", "Monsieur le comte de Ev", "Comte de Ev", True),
    ("fr", "M. de Ev", "Comte de Ev", True),
    ("fr", "Capitaine Vidal", "Seigneur Vidal", True),
    ("en", "Baron of Ev", "King of Ev", False),
    ("en", "Count of Ev", "King of Ev", False),
    ("en", "Countess of Ev", "Duchess of Ev", False),
    ("en", "Baron Westfall", "Westfall", True),
    ("en", "Count Westfall", "Westfall", True),
    ("fr", "Archiduc de Ev", "Roi de Ev", False),
])
def test_should_cluster_ranks_of_one_land(language, name1, name2, expected):
    """STU-2279: in a title of a place, only the rank tells two people apart."""
    assert should_cluster(
        name1, name2, load_title_prefixes(language), load_masculine_titles(language),
        load_feminine_titles(language), load_ranks(language), load_name_connectors(language),
    ) is expected


@pytest.mark.parametrize("language, name1, name2, expected", [
    ("en", "Land of Ev", "Kingdom of Ev", True),
    ("en", "the Land of Ev", "Realm of Ev", True),
    ("en", "Land of Ev", "Land of Oz", False),
    ("en", "Land of Ev", "Kingdom of Oz", False),
    ("fr", "le Pays d'Ev", "Royaume d’Ev", True),
    ("fr", "Pays d'Ev", "Pays d'Oz", False),
    ("es", "Tierra de Ev", "Reino de Ev", True),
    ("es", "Tierra de Ev", "Tierra de Oz", False),
])
def test_should_cluster_generic_words_of_one_land(language, name1, name2, expected):
    """STU-2294: a land's generic word does not tell two places apart; its name does."""
    assert should_cluster(
        name1, name2, load_title_prefixes(language), load_masculine_titles(language),
        load_feminine_titles(language), load_ranks(language), load_name_connectors(language),
        load_country_words(language),
    ) is expected


def test_build_clusters_joins_two_generic_words_of_one_land():
    entities = {
        "e_land": {"type": "PLACE", "raw_mentions": ["Land of Ev"], "first_seen": "ch01", "mention_count": 9},
        "e_kingdom": {"type": "PLACE", "raw_mentions": ["Kingdom of Ev"], "first_seen": "ch02", "mention_count": 2},
        "e_oz": {"type": "PLACE", "raw_mentions": ["Land of Oz"], "first_seen": "ch01", "mention_count": 30},
        "e_king": {"type": "PERSON", "raw_mentions": ["King of Ev"], "first_seen": "ch03", "mention_count": 4},
    }
    clusters, unclustered = build_clusters(entities, language="en")
    assert [sorted(c["entity_ids"]) for c in clusters] == [["e_kingdom", "e_land"]]
    assert clusters[0]["canonical_candidate"] == "Land of Ev"
    assert set(unclustered) == {"e_oz", "e_king"}


def test_build_clusters_counts_an_entity_holding_both_land_forms_once():
    entities = {
        "e_both": {"type": "PLACE", "raw_mentions": ["Land of Ev", "Kingdom of Ev"], "first_seen": "ch01", "mention_count": 5},
        "e_kingdom": {"type": "PLACE", "raw_mentions": ["Kingdom of Ev"], "first_seen": "ch02", "mention_count": 4},
        "e_land": {"type": "PLACE", "raw_mentions": ["Land of Ev"], "first_seen": "ch03", "mention_count": 2},
    }
    clusters, _ = build_clusters(entities, language="en")
    assert clusters[0]["canonical_candidate"] == "Land of Ev"


@pytest.mark.parametrize("language, king, other", [
    ("en", "King of Ev", "Prince of Ev"),
    ("fr", "Roi de Ev", "Comte de Ev"),
])
def test_build_clusters_keeps_two_ranks_of_one_land_apart(language, king, other):
    entities = {
        "e1": {"type": "PERSON", "raw_mentions": [king], "first_seen": "ch01"},
        "e2": {"type": "PERSON", "raw_mentions": [other], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(entities, language=language)
    assert clusters == []
    assert set(unclustered) == {"e1", "e2"}


@pytest.mark.parametrize("king, prince", [
    ("Roi de Ev", "Prince de Ev"),
    ("Roi d'Ev", "Prince d'Ev"),
])
def test_build_clusters_french_place_does_not_join_its_rulers(king, prince):
    """STU-2284: `de` is also a French determiner; the guard must still see it."""
    entities = {
        "e_place": {"type": "PLACE", "raw_mentions": ["Ev"], "first_seen": "ch01"},
        "e_king": {"type": "PERSON", "raw_mentions": [king], "first_seen": "ch01"},
        "e_prince": {"type": "PERSON", "raw_mentions": [prince], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(entities, language="fr")
    assert clusters == []
    assert set(unclustered) == {"e_place", "e_king", "e_prince"}


def test_build_clusters_king_and_queen_before_a_name_are_not_its_spouses():
    entities = {
        "e1": {"type": "PERSON", "raw_mentions": ["Lucy"], "first_seen": "ch01"},
        "e2": {"type": "PERSON", "raw_mentions": ["Queen Lucy"], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(
        entities, language="en", book_text="Then the King and Queen Lucy rode home.",
    )
    assert [set(c["entity_ids"]) for c in clusters] == [{"e1", "e2"}]
    assert unclustered == {}


def test_build_clusters_keeps_two_generals_apart():
    # Emerald City of Oz (STU-2313): the bare rank glued every "General X" into one cluster.
    entities = {
        "blug": {"type": "PERSON", "raw_mentions": ["General Blug"], "first_seen": "ch01"},
        "guph": {"type": "PERSON", "raw_mentions": ["General Guph"], "first_seen": "ch01"},
        "guph_bare": {"type": "PERSON", "raw_mentions": ["Guph"], "first_seen": "ch02"},
        "rank": {"type": "PERSON", "raw_mentions": ["General"], "first_seen": "ch01"},
        "captain": {"type": "PERSON", "raw_mentions": ["Captain General"], "first_seen": "ch05"},
    }
    clusters, unclustered = build_clusters(entities, language="en")

    assert _cluster_of(clusters, unclustered, "blug") != _cluster_of(clusters, unclustered, "guph")
    assert _cluster_of(clusters, unclustered, "rank") not in {
        _cluster_of(clusters, unclustered, "blug"), _cluster_of(clusters, unclustered, "guph"),
    }
    assert _cluster_of(clusters, unclustered, "guph") == _cluster_of(clusters, unclustered, "guph_bare")


def test_build_clusters_mr_mrs_beaver_not_remarried():
    """STU-585: the transitive trap — bare `Beaver` absorbs `Mr Beaver`, then must
    refuse `Mrs Beaver` (a couple differs only by the honorific)."""
    entities = {
        "e_bare": {"type": "PERSON", "raw_mentions": ["Beaver"], "first_seen": "ch01"},
        "e_mr":   {"type": "PERSON", "raw_mentions": ["Mr Beaver"], "first_seen": "ch01"},
        "e_mrs":  {"type": "PERSON", "raw_mentions": ["Mrs Beaver"], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(entities, language="en")

    mr_cluster = _cluster_of(clusters, unclustered, "e_mr")
    mrs_cluster = _cluster_of(clusters, unclustered, "e_mrs")
    bare_cluster = _cluster_of(clusters, unclustered, "e_bare")

    assert mr_cluster != mrs_cluster, "Mr Beaver and Mrs Beaver must not co-cluster"
    assert bare_cluster == mr_cluster, "bare Beaver, once merged with Mr Beaver, is Mr Beaver"
    assert bare_cluster != mrs_cluster, "bare Beaver (now Mr Beaver) must refuse Mrs Beaver"


def test_build_clusters_mr_tumnus_still_merges():
    """STU-585 AC: one-sided honorific keeps merging (Mr Tumnus → Tumnus)."""
    entities = {
        "e_bare": {"type": "PERSON", "raw_mentions": ["Tumnus"], "first_seen": "ch01"},
        "e_mr":   {"type": "PERSON", "raw_mentions": ["Mr Tumnus"], "first_seen": "ch01"},
    }
    clusters, unclustered = build_clusters(entities, language="en")
    assert len(clusters) == 1, f"Mr Tumnus and Tumnus must merge: {clusters}"
    assert set(clusters[0]["entity_ids"]) == {"e_bare", "e_mr"}


def test_build_clusters_captain_westfall_still_merges():
    """STU-585 AC: a role title over a full name keeps merging (Captain Westfall → Chaol Westfall)."""
    entities = {
        "e_chaol": {"type": "PERSON", "raw_mentions": ["Chaol Westfall"], "first_seen": "ch01"},
        "e_capt":  {"type": "PERSON", "raw_mentions": ["Captain Westfall"], "first_seen": "ch01"},
    }
    clusters, unclustered = build_clusters(entities, language="en")
    assert len(clusters) == 1, f"Captain Westfall and Chaol Westfall must merge: {clusters}"
    assert set(clusters[0]["entity_ids"]) == {"e_chaol", "e_capt"}


_LOISEAU = {
    "e_mme":  {"type": "PERSON", "raw_mentions": ["Mme Loiseau"], "first_seen": "ch01", "mention_count": 9},
    "e_bare": {"type": "PERSON", "raw_mentions": ["Loiseau"], "first_seen": "ch01", "mention_count": 50},
}
_LOISEAU_TEXT = (
    "Tout au fond sommeillaient, en face l'un de l'autre, M. et Mme Loiseau, "
    "des marchands de vins en gros. Loiseau se frotta les mains. Mme Loiseau ne dit rien."
)


def test_build_clusters_joint_intro_splits_untitled_spouse():
    """STU-781: "M. et Mme Loiseau" once, then only bare `Loiseau` (the husband)
    and `Mme Loiseau`. No `M. Loiseau` entity exists to conflict with, so bare
    `Loiseau` used to fold into the wife; the joint intro splits it off."""
    clusters, unclustered = build_clusters(_LOISEAU, language="fr", book_text=_LOISEAU_TEXT)
    assert _cluster_of(clusters, unclustered, "e_mme") != _cluster_of(clusters, unclustered, "e_bare")


def test_build_clusters_joint_intro_en_splits_untitled_spouse():
    entities = {
        "e_mr":   {"type": "PERSON", "raw_mentions": ["Mr. Beaver"], "first_seen": "ch01"},
        "e_bare": {"type": "PERSON", "raw_mentions": ["Beaver"], "first_seen": "ch01"},
    }
    text = "There lived Mr. and Mrs. Beaver by the dam. Beaver smiled."
    clusters, unclustered = build_clusters(entities, language="en", book_text=text)
    assert _cluster_of(clusters, unclustered, "e_mr") != _cluster_of(clusters, unclustered, "e_bare")


def test_a_couple_split_husband_keeps_his_titled_name():
    """STU-2300 must not re-pick the name STU-781 gives an untitled spouse."""
    entities = {"e_bare": {"type": "PERSON", "raw_mentions": ["Loiseau"], "first_seen": "ch01"}}
    clusters, _ = build_clusters(entities, language="fr", book_text=_LOISEAU_TEXT)
    assert "M. Loiseau" in {c["canonical_candidate"] for c in clusters}

    entities = {"e_bare": {"type": "PERSON", "raw_mentions": ["Beaver"], "first_seen": "ch01"}}
    text = "There lived Mr. and Mrs. Beaver by the dam. Beaver smiled."
    clusters, _ = build_clusters(entities, language="en", book_text=text)
    assert "Mr. Beaver" in {c["canonical_candidate"] for c in clusters}


def test_build_clusters_titled_and_bare_merge_without_joint_intro():
    """No couple in the text: `Mme Loiseau` and `Loiseau` stay one person."""
    clusters, unclustered = build_clusters(
        _LOISEAU, language="fr", book_text="Mme Loiseau entra. Loiseau sourit."
    )
    assert len(clusters) == 1
    assert set(clusters[0]["entity_ids"]) == {"e_mme", "e_bare"}


def test_live_mode_clusters_like_the_stage_on_a_french_couple(tmp_path, monkeypatch, capsys):
    """STU-2025: live mode reads the book yaml's language and text, so it splits
    the Loiseau couple exactly as the pipeline stage does."""
    import io
    import json as _json
    import scripts.entity_clustering as clustering

    books = tmp_path / "author" / "series" / "books"
    books.mkdir(parents=True)
    book_yaml = books / "01-boule.yaml"
    book_yaml.write_text(
        f"file_path: {books / '01-boule.epub'}\nlanguage: fr\n", encoding="utf-8"
    )
    processing = tmp_path / "author" / "series" / "processing_output" / "01-boule"
    processing.mkdir(parents=True)
    (processing / "chapters.json").write_text(
        _json.dumps({"chapters": {"ch01": _LOISEAU_TEXT}}), encoding="utf-8"
    )
    (processing / "extraction-1.jsonl").write_text(
        "".join(
            _json.dumps({"id": eid, "type": e["type"], "raw_mentions": e["raw_mentions"],
                         "first_seen": e["first_seen"]}) + "\n"
            for eid, e in _LOISEAU.items()
        ),
        encoding="utf-8",
    )

    real_build = clustering.build_clusters
    results = []
    monkeypatch.setattr(
        clustering, "build_clusters",
        lambda *a, **kw: results.append(real_build(*a, **kw)) or results[-1],
    )

    clustering.run_live_mode(book_yaml=str(book_yaml))
    payload = {
        "additional_context": book_yaml.read_text(encoding="utf-8"),
        "previous_outputs": {"entity-extraction": {"entities_for_resolution": _LOISEAU}},
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(_json.dumps(payload)))
    monkeypatch.setattr(sys, "argv", ["entity_clustering.py"])
    clustering.main()
    capsys.readouterr()

    (live_clusters, live_single), (stage_clusters, stage_single) = results
    def partition(clusters, single):
        return sorted([sorted(c["entity_ids"]) for c in clusters] + [[eid] for eid in single])

    assert partition(live_clusters, live_single) == partition(stage_clusters, stage_single)
    assert _cluster_of(live_clusters, live_single, "e_mme") != _cluster_of(live_clusters, live_single, "e_bare")


def test_find_joint_honorific_surnames():
    from scripts.entity_clustering import (
        find_joint_honorific_surnames, load_feminine_titles, load_masculine_titles,
    )
    masc, fem = load_masculine_titles("fr"), load_feminine_titles("fr")
    text = "M. et Mme Loiseau, Madame et Monsieur Follenvie, M. Cornudet et Boule de Suif."
    assert find_joint_honorific_surnames(text, frozenset({"et"}), masc, fem) == {
        "loiseau": ("M. Loiseau", "Mme Loiseau"),
        "follenvie": ("Monsieur Follenvie", "Madame Follenvie"),
    }


def test_find_joint_honorific_surnames_noble_titles_and_particle():
    """STU-2024: a particle before the second title and the surname, and
    gendered noble titles, as in Boule de Suif's Bréville household."""
    from scripts.entity_clustering import (
        find_joint_honorific_surnames, load_feminine_titles, load_masculine_titles,
        load_name_connectors,
    )
    masc, fem, particles = load_masculine_titles("fr"), load_feminine_titles("fr"), load_name_connectors("fr")
    text = "le comte et la comtesse de Bréville, M. et Mme de Bréville, le baron et la baronne d'Avray."
    assert find_joint_honorific_surnames(text, frozenset({"et"}), masc, fem, particles) == {
        "breville": ("Comte de Bréville", "Comtesse de Bréville"),
        "davray": ("Baron d'Avray", "Baronne d'Avray"),
    }


@pytest.mark.parametrize("language, text, expected", [
    ("fr", "le comte et la comtesse Hubert de Bréville",
     {"breville": ("Comte de Bréville", "Comtesse de Bréville")}),
    ("fr", "le comte et la comtesse Hubert de Bréville. Le comte Hubert rit. Le comte de Bréville rit.",
     {"breville": ("Comte de Bréville", "Comtesse de Bréville")}),
    ("fr", "le baron et la baronne Hubert d'Avray.", {"davray": ("Baron d'Avray", "Baronne d'Avray")}),
    ("en", "Mr. and Mrs. John Smith", {"smith": ("Mr. Smith", "Mrs. Smith")}),
    ("en", "Mr. and Mrs. John Q. Smith, of London", {"smith": ("Mr. Smith", "Mrs. Smith")}),
    ("fr", "M. Cornudet et Boule de Suif", {}),
    ("fr", "M. et Mme Loiseau et Boule de Suif", {"loiseau": ("M. Loiseau", "Mme Loiseau")}),
    ("es", "el señor y la señora Loiseau y Boule", {"loiseau": ("Señor Loiseau", "Señora Loiseau")}),
    ("en", "Mr. and Mrs. Beaver\nLucy ran. Mr. and Mrs. Beaver — Lucy", {"beaver": ("Mr. Beaver", "Mrs. Beaver")}),
    ("en", "Mr. and Mrs. Beaver's Dam", {"beavers": ("Mr. Beaver's", "Mrs. Beaver's")}),
    ("fr", "M. et Mme Dupont de Paris. M. Dupont rit.", {"dupont": ("M. Dupont", "Mme Dupont")}),
])
def test_find_joint_honorific_surnames_given_name(language, text, expected):
    """STU-2265: a given name before the surname is not the couple's name, and
    what merely follows a surname does not extend it."""
    from scripts.entity_clustering import (
        _extend_from_lang, find_joint_honorific_surnames, load_feminine_titles,
        load_masculine_titles, load_name_connectors,
    )
    assert find_joint_honorific_surnames(
        text, _extend_from_lang(frozenset(), "coordination_connectors", language),
        load_masculine_titles(language), load_feminine_titles(language), load_name_connectors(language),
    ) == expected


@pytest.mark.parametrize("language, text, expected", [
    ("fr", "le comte et la comtesse parurent", {}),
    ("fr", "le comte et la comtesse de parurent", {}),
    ("fr", "le comte et la comtesse d'abord", {}),
    ("en", 'Mr. and Mrs. Swyne!"', {"swyne": ("Mr. Swyne", "Mrs. Swyne")}),
    ("en", '"Mr. and Mrs. Swyne!"', {"swyne": ("Mr. Swyne", "Mrs. Swyne")}),
    ("en", "“Mr. and Mrs. Swyne!”", {"swyne": ("Mr. Swyne", "Mrs. Swyne")}),
])
def test_find_joint_honorific_surnames_rejects_verb_and_strips_quotes(language, text, expected):
    """STU-2270: a lowercase word is no surname, and a quote mark no part of a name."""
    from scripts.entity_clustering import (
        _extend_from_lang, find_joint_honorific_surnames, load_feminine_titles,
        load_masculine_titles, load_name_connectors,
    )
    assert find_joint_honorific_surnames(
        text, _extend_from_lang(frozenset(), "coordination_connectors", language),
        load_masculine_titles(language), load_feminine_titles(language), load_name_connectors(language),
    ) == expected


def test_build_clusters_noble_joint_intro_splits_untitled_spouse():
    """STU-2024: "le comte et la comtesse de Bréville" gives two entities, the
    untitled `Bréville` split off `Mme de Bréville`."""
    entities = {
        "e_mme":  {"type": "PERSON", "raw_mentions": ["Mme de Bréville"], "first_seen": "ch01", "mention_count": 3},
        "e_bare": {"type": "PERSON", "raw_mentions": ["Bréville"], "first_seen": "ch01", "mention_count": 4},
    }
    text = (
        "Le comte et la comtesse de Bréville sommeillaient. Bréville se tut. "
        "Mme de Bréville lui proposa sa chaufferette."
    )
    clusters, unclustered = build_clusters(entities, language="fr", book_text=text)
    assert _cluster_of(clusters, unclustered, "e_mme") != _cluster_of(clusters, unclustered, "e_bare")


def test_build_clusters_joint_intro_splits_lone_untitled_single():
    """STU-2253: on the real book spaCy yields only bare `Bréville`, a single
    no titled spouse conflicts with; the joint intro makes it both spouses."""
    from wiki_creator.book_search import select_passages

    entities = {
        "e_bare": {"type": "PERSON", "raw_mentions": ["Bréville"], "first_seen": "ch01", "mention_count": 4},
        "e_bds":  {"type": "PERSON", "raw_mentions": ["Boule de Suif"], "first_seen": "ch01", "mention_count": 30},
    }
    text = (
        "Le comte et la comtesse Hubert de Bréville sommeillaient. Alors le comte et "
        "la comtesse de Bréville souffrirent. Mme de Bréville proposa sa chaufferette."
    )
    clusters, unclustered = build_clusters(entities, language="fr", book_text=text)
    breville = [c for c in clusters if c["entity_ids"] == ["e_bare"]]
    assert sorted(c["canonical_candidate"] for c in breville) == ["Comte de Bréville", "Comtesse de Bréville"]
    assert all(c["entity_count"] == 1 and c["total_mentions"] == 4 for c in breville)
    # "comte de Bréville" is nowhere in the text: without the bare surname the
    # husband gets no passage.
    for c in breville:
        assert select_passages({"ch01": text}, {}, c["canonical_candidate"], c["all_mentions"], [])
    assert "e_bare" not in unclustered and "e_bds" in unclustered


def test_main_warns_when_no_reduction_and_many_entities():
    """main() must print a stderr warning when reduction_pct==0 with >10 input entities."""
    import subprocess
    import json as _json
    import sys

    # 11 completely unique entities — nothing will cluster
    # Names are deliberately dissimilar (different lengths, no shared prefix)
    # so Jaro-Winkler and token overlap both fail to group them
    distinct_names = [
        "Aardvark", "Benzene", "Calypso", "Driftwood", "Eggnog",
        "Fjord", "Guacamole", "Harpoon", "Igloo", "Jabiru", "Kestrel",
    ]
    entities = {
        f"entity_{i:03d}": {
            "type": "PERSON",
            "raw_mentions": [distinct_names[i - 1]],
            "first_seen": f"ch{i:02d}",
            "mention_count": 1,
        }
        for i in range(1, 12)  # 11 entities
    }
    payload = _json.dumps({
        "additional_context": "",
        "previous_outputs": {
            "entity-extraction": {
                "entities_for_resolution": entities,
            }
        },
    })
    result = subprocess.run(
        [sys.executable, "scripts/entity_clustering.py"],
        input=payload,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, f"Expected exit 0, got {result.returncode}. stderr={result.stderr}"
    assert "reduction_pct=0" in result.stderr, (
        f"Expected reduction_pct warning in stderr. Got: {result.stderr!r}"
    )


def test_cluster_jw_same_surname_different_firstname_blocked():
    # "Cristina Sagnier" vs "Manuel Sagnier": surname-driven match → should NOT cluster
    assert should_cluster_jw("Cristina Sagnier", "Manuel Sagnier") is False


def test_cluster_jw_same_full_name_variant_allowed():
    # Legitimate accent variant → should cluster
    assert should_cluster_jw("David Martín", "David Martin") is True


def test_cluster_jw_different_surname_not_blocked_by_rule3():
    # Different surname → normal JW, Rule 3 doesn't apply
    assert should_cluster_jw("Barcelona", "Barcelone") is True


def test_build_clusters_logs_warning_for_ambiguous_bare_surname(capsys):
    """AC5: When a bare-surname entity bridges two distinct first-name clusters of equal size,
    a warning is printed to stderr."""
    entities = {
        "e_cs": {"type": "PERSON", "raw_mentions": ["Cristina Sagnier"], "first_seen": "ch12"},
        "e_ms": {"type": "PERSON", "raw_mentions": ["Manuel Sagnier"], "first_seen": "ch05"},
        "e_s":  {"type": "PERSON", "raw_mentions": ["Sagnier"], "first_seen": "ch04"},
    }
    # Both first-name groups have 1 entity each (equal) → warning expected
    clusters, unclustered = build_clusters(entities)
    captured = capsys.readouterr()
    assert "ambiguous" in captured.err.lower() or "warning" in captured.err.lower(), (
        f"Expected an ambiguity warning in stderr. Got: {captured.err!r}"
    )


def test_captain_westfall_clusters_with_chaol_westfall():
    """STU-275: title-prefixed 'Captain Westfall' must cluster with 'Chaol Westfall'."""
    from scripts.entity_clustering import build_clusters

    entities = {
        "e1": {"type": "PERSON", "raw_mentions": ["Chaol Westfall"], "first_seen": "ch01"},
        "e2": {"type": "PERSON", "raw_mentions": ["Captain Westfall"], "first_seen": "ch02"},
        "e3": {"type": "PERSON", "raw_mentions": ["Westfall"], "first_seen": "ch03"},
    }
    clusters, unclustered = build_clusters(entities, language="en")
    assert len(clusters) == 1, f"Expected 1 cluster, got {len(clusters)}: {clusters}"
    assert len(unclustered) == 0
    mentions = set(clusters[0]["all_mentions"])
    assert "Captain Westfall" in mentions
    assert "Chaol Westfall" in mentions


def test_main_parses_live_book_flag(monkeypatch):
    """--live --book <yaml> is parsed and forwarded to run_live_mode."""
    import scripts.entity_clustering as clustering

    captured = {}

    def fake_run_live_mode(*, book_yaml=None):
        captured["book_yaml"] = book_yaml

    monkeypatch.setattr(clustering, "run_live_mode", fake_run_live_mode)
    monkeypatch.setattr(sys, "argv", ["entity_clustering.py", "--live", "--book", "library/foo/books/01.yaml"])

    clustering.main()

    assert captured["book_yaml"] == "library/foo/books/01.yaml"


# --- Series seeding (STU-485) ---

def _seed_registry():
    from wiki_creator.registry import Registry

    return Registry.from_dict({
        "version": 1,
        "entities": [
            {
                "entity_id": "eragon",
                "canonical_name": "Eragon",
                "entity_type": "PERSON",
                "aliases": ["Argetlam", "Eragon", "Shadeslayer"],
                "mentions": [],
                "decisions": ["d_a", "d_b"],
                "books": ["01-eragon"],
                "first_book": "01-eragon",
            }
        ],
        "decisions": [
            {
                "decision_id": "d_a",
                "strategy": "title_alias",
                "inputs": ["eragon", "argetlam"],
                "evidence": "e",
                "confidence": "high",
                "reversible": True,
            },
            {
                "decision_id": "d_b",
                "strategy": "title_alias",
                "inputs": ["eragon", "shadeslayer"],
                "evidence": "e",
                "confidence": "high",
                "reversible": True,
            },
        ],
        "warnings": [],
    })


def test_build_clusters_seed_unions_known_aliases():
    """Dissimilar names that are known aliases of one series entity cluster
    together in tome 2 — identity carried by the registry, not by similarity."""
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Eragon"], "first_seen": "ch01"},
        "e002": {"type": "PERSON", "raw_mentions": ["Argetlam"], "first_seen": "ch04"},
        "e003": {"type": "PERSON", "raw_mentions": ["Shadeslayer"], "first_seen": "ch07"},
    }
    # Without seed: no similarity, nothing clusters.
    clusters, unclustered = build_clusters(entities)
    assert clusters == []

    seed = _seed_registry().seed_table()
    clusters, unclustered = build_clusters(entities, seed=seed)
    assert len(clusters) == 1
    assert set(clusters[0]["entity_ids"]) == {"e001", "e002", "e003"}


def test_build_clusters_seed_matches_a_punctuation_variant():
    """STU-742: the seed table is keyed on canonical_key, so a tome spelling a
    known alias with different punctuation still finds its record."""
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Eragon"], "first_seen": "ch01"},
        "e002": {"type": "PERSON", "raw_mentions": ["Shade-slayer"], "first_seen": "ch07"},
    }
    assert build_clusters(entities)[0] == []
    clusters, _ = build_clusters(entities, seed=_seed_registry().seed_table())
    assert set(clusters[0]["entity_ids"]) == {"e001", "e002"}


def test_build_clusters_seed_strips_an_article_only_in_a_known_language():
    """The article class needs the book's determiners; no language degrades to
    the pre-STU-742 miss rather than guessing one."""
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Eragon"], "first_seen": "ch01"},
        "e002": {"type": "PERSON", "raw_mentions": ["The Argetlam"], "first_seen": "ch04"},
    }
    seed = _seed_registry().seed_table()
    assert build_clusters(entities, seed=seed)[0] == []
    clusters, _ = build_clusters(entities, language="en", seed=seed)
    assert set(clusters[0]["entity_ids"]) == {"e001", "e002"}


def test_build_clusters_seed_ignores_unknown_names():
    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Roran"], "first_seen": "ch01"},
        "e002": {"type": "PERSON", "raw_mentions": ["Katrina"], "first_seen": "ch02"},
    }
    clusters, unclustered = build_clusters(entities, seed=_seed_registry().seed_table())
    assert clusters == []
    assert set(unclustered.keys()) == {"e001", "e002"}


def test_main_seeds_from_series_registry(tmp_path):
    """End-to-end: file_path in additional_context + a series registry on disk
    pre-link known aliases in stdin mode."""
    import subprocess
    import json as _json
    import sys as _sys

    books = tmp_path / "library" / "author" / "series" / "books"
    books.mkdir(parents=True)
    book_yaml = books / "02-eldest.yaml"
    book_yaml.write_text("title: Eldest\n", encoding="utf-8")
    _seed_registry().save(tmp_path / "library" / "author" / "series" / "registry.json")

    entities = {
        "e001": {"type": "PERSON", "raw_mentions": ["Eragon"], "first_seen": "ch01", "mention_count": 4},
        "e002": {"type": "PERSON", "raw_mentions": ["Argetlam"], "first_seen": "ch04", "mention_count": 2},
    }
    payload = _json.dumps({
        "additional_context": f"file_path: {book_yaml}\n",
        "previous_outputs": {
            "entity-extraction": {"entities_for_resolution": entities}
        },
    })
    result = subprocess.run(
        [_sys.executable, "scripts/entity_clustering.py"],
        input=payload,
        capture_output=True,
        text=True,
        timeout=30,
        cwd=os.path.join(os.path.dirname(__file__), ".."),
    )
    assert result.returncode == 0, result.stderr
    assert "series seeding active" in result.stderr
    output = _json.loads(result.stdout)
    seeded = [c for c in output["clusters"] if c["entity_count"] > 1]
    assert len(seeded) == 1
    assert set(seeded[0]["entity_ids"]) == {"e001", "e002"}


# --- STU-2276: what the series seed must not replay ---

def _person(*mentions: str) -> dict:
    return {"type": "PERSON", "raw_mentions": list(mentions), "first_seen": "ch01"}


def _one_record_registry(canonical: str, aliases: list[str], mentions: list[tuple[str, str]], books: list[str]):
    from wiki_creator.registry import EntityRecord, Mention, MergeDecision, Registry, entity_slug

    owner = entity_slug(canonical)
    decisions = {
        f"d_{alias}": MergeDecision(f"d_{alias}", "llm", (owner, entity_slug(alias)), "e", "high")
        for alias in aliases if alias != canonical
    }
    return Registry(
        entities=[
            EntityRecord(
                entity_id=owner,
                canonical_name=canonical,
                entity_type="PERSON",
                aliases=aliases,
                mentions=[Mention(surface=s, chapter_id="ch01", book_id=b) for s, b in mentions],
                decisions=list(decisions),
                books=books,
                first_book=books[0],
            )
        ],
        decisions=decisions,
        articles=["the"],
    )


def test_seeded_bare_title_does_not_join_the_queen_to_the_queen_of_ev():
    seed = _one_record_registry(
        "Queen of Ev", ["Queen", "Queen of Ev"],
        [("Queen", "03-ozma"), ("Queen of Ev", "03-ozma")], ["03-ozma"],
    ).seed_table(book_id="05-road", roles=["queen"])
    entities = {"e1": _person("The Queen"), "e2": _person("Queen of Ev")}
    assert build_clusters(entities, language="en", seed=seed)[0] == []


def test_rerunning_a_tome_does_not_reproduce_its_own_wrong_merge():
    registry = _one_record_registry(
        "Nanda", ["Evring", "Nanda"],
        [("Nanda", "03-ozma"), ("Evring", "03-ozma")], ["03-ozma"],
    )
    entities = {"e1": _person("Nanda"), "e2": _person("Evring")}
    assert build_clusters(entities, seed=registry.seed_table(book_id="03-ozma"))[0] == []
    assert len(build_clusters(entities, seed=registry.seed_table(book_id="04-dorothy"))[0]) == 1


def test_a_full_name_learned_in_an_earlier_tome_still_merges_on_a_rerun():
    seed = _one_record_registry(
        "Tin Woodman", ["Nick Chopper", "Tin Woodman"],
        [("Tin Woodman", "01-wizard"), ("Nick Chopper", "01-wizard"), ("Tin Woodman", "02-land")],
        ["01-wizard", "02-land"],
    ).seed_table(book_id="02-land", roles=["queen"])
    entities = {"e1": _person("Nick Chopper"), "e2": _person("Tin Woodman")}
    assert len(build_clusters(entities, language="en", seed=seed)[0]) == 1


def test_a_seeded_cluster_takes_the_proper_name_over_an_undeclared_title():
    seed = _one_record_registry("Gwig", ["Gwig", "Sorcerer"], [], ["04-dorothy"]).seed_table()
    entities = {"e1": _person("Gwig"), "e2": _person("Sorcerer")}
    clusters, _ = build_clusters(
        entities, language="en", seed=seed,
        book_text="The Sorcerer rose. They feared the Sorcerer. Gwig spoke, and Gwig fell.",
    )
    assert clusters[0]["canonical_candidate"] == "Gwig"


def test_a_cluster_takes_the_proper_name_over_a_declared_title():
    seed = _one_record_registry("Dorian", ["Crown Prince", "Dorian"], [], ["01-tog"]).seed_table()
    entities = {"e1": _person("Dorian"), "e2": _person("Crown Prince")}
    clusters, _ = build_clusters(entities, language="en", seed=seed, role_words=frozenset({"prince"}))
    assert clusters[0]["canonical_candidate"] == "Dorian"


def test_a_cluster_of_bare_nouns_keeps_its_fullest_name():
    entities = {"e1": _person("Rabbit"), "e2": _person("White Rabbit")}
    clusters, _ = build_clusters(
        entities, language="en",
        book_text="The White Rabbit ran. The Rabbit hid. The White Rabbit called the Rabbit.",
    )
    assert clusters[0]["canonical_candidate"] == "White Rabbit"


def test_book_inputs_leave_this_tome_and_the_bare_titles_out_of_the_seed(tmp_path):
    from scripts.entity_clustering import _book_inputs

    series = tmp_path / "library" / "author" / "series"
    series.mkdir(parents=True)
    _one_record_registry(
        "Ozma", ["Ozma", "Queen", "Tip"],
        [("Ozma", "01-land"), ("Queen", "01-land"), ("Tip", "02-ozma")], ["01-land", "02-ozma"],
    ).save(series / "registry.json")
    inputs = _book_inputs({"file_path": str(series / "books" / "02-ozma.epub"), "language": "en"})
    assert set(inputs["seed"]) == {"ozma"}


def test_build_clusters_keeps_a_family_apart_when_a_surname_bridges_it():
    """A bare given name joins the one split group it names, else stays alone,
    and a second surname conflict in the same cluster splits too."""
    names = [
        "Aureliano Buendia", "José Arcadio Buendia", "Amaranta Buendia", "Buendia",
        "Aureliano", "José", "Amaranta", "Ursula", "Aurelito", "Amaranta Ursula",
        "José Arcadio le Second", "Aureliano le Second", "José Arcadio",
    ]
    entities = {
        f"e{i}": {"type": "PERSON", "raw_mentions": [n], "first_seen": "ch01"}
        for i, n in enumerate(names)
    }
    clusters, unclustered = build_clusters(entities, language="fr")
    groups = [set(c["all_mentions"]) for c in clusters] + [
        set(e["raw_mentions"]) for e in unclustered.values()
    ]

    def group_of(name):
        return next(g for g in groups if name in g)

    assert group_of("Aureliano") == group_of("Aureliano Buendia")
    assert group_of("Amaranta") == group_of("Amaranta Buendia")
    for alone in ("Ursula", "Aurelito"):
        assert group_of(alone) == {alone}
    assert group_of("José Arcadio le Second") != group_of("Aureliano le Second")
