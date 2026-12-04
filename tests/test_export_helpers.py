# tests/test_export_helpers.py
from wiki_creator.export_helpers import (
    index_limits,
    page_filename,
    category_labels,
    category_tags,
    main_page_content,
)


def test_page_filename_replaces_spaces():
    assert page_filename("David Martín") == "David_Martín"


def test_page_filename_preserves_accents():
    assert page_filename("Barcelone") == "Barcelone"


def test_page_filename_sanitizes_slashes():
    assert "/" not in page_filename("Le Café / Bar")


def test_page_filename_caps_length_for_very_long_titles():
    long_title = "A " * 200  # a grounded event description can run this long (STU-502)
    filename = page_filename(long_title)
    assert len(filename) <= 200


def test_page_filename_stays_distinct_past_the_cutoff():
    filename_a = page_filename("A " * 200 + "one")
    filename_b = page_filename("A " * 200 + "two")
    assert filename_a != filename_b


def test_category_tags_principal_person():
    labels = {
        "persons": "Personnages",
        "principal": "Personnages principaux",
        "secondary": "Personnages secondaires",
        "locations": "Lieux",
        "organizations": "Organisations",
    }
    tags = category_tags("PERSON", "principal", labels)
    assert "[[Category:Personnages]]" in tags
    assert "[[Category:Personnages principaux]]" in tags


def test_category_tags_secondary_person():
    labels = {
        "persons": "Personnages",
        "principal": "Personnages principaux",
        "secondary": "Personnages secondaires",
        "locations": "Lieux",
        "organizations": "Organisations",
    }
    tags = category_tags("PERSON", "secondary", labels)
    assert "[[Category:Personnages]]" in tags
    assert "[[Category:Personnages secondaires]]" in tags
    assert "[[Category:Personnages principaux]]" not in tags


def test_category_tags_figurant_person():
    labels = {
        "persons": "Personnages",
        "principal": "Personnages principaux",
        "secondary": "Personnages secondaires",
        "locations": "Lieux",
        "organizations": "Organisations",
    }
    tags = category_tags("PERSON", "figurant", labels)
    assert "[[Category:Personnages]]" in tags
    assert "[[Category:Personnages principaux]]" not in tags


def test_category_tags_place():
    labels = {"persons": "P", "principal": "P", "secondary": "P",
              "locations": "Lieux", "organizations": "O"}
    tags = category_tags("PLACE", "principal", labels)
    assert "[[Category:Lieux]]" in tags


def test_category_tags_org():
    labels = {"persons": "P", "principal": "P", "secondary": "P",
              "locations": "L", "organizations": "Organisations"}
    tags = category_tags("ORG", "principal", labels)
    assert "[[Category:Organisations]]" in tags


def _labels_with_tomes():
    return {
        "persons": "Personnages",
        "principal": "Personnages principaux",
        "secondary": "Personnages secondaires",
        "locations": "Lieux",
        "organizations": "Organisations",
        "persons_by_tome": "Personnages du Tome {n}",
        "locations_by_tome": "Lieux du Tome {n}",
        "organizations_by_tome": "Organisations du Tome {n}",
    }


def test_category_tags_person_present_in_two_tomes_gets_both_categories():
    # STU-486 test spec: an entity present in tomes 1 and 2 comes out with
    # both per-tome categories.
    tags = category_tags(
        "PERSON", "principal", _labels_with_tomes(),
        books=["01-throne-of-glass", "02-crown-of-midnight"],
    )
    assert "[[Category:Personnages du Tome 1]]" in tags
    assert "[[Category:Personnages du Tome 2]]" in tags


def test_category_tags_tome_two_only_entity_has_no_tome_one_category():
    # STU-486 test spec: a tome-2-only entity does not carry the tome 1 category.
    tags = category_tags(
        "PERSON", "principal", _labels_with_tomes(), books=["02-crown-of-midnight"]
    )
    assert "[[Category:Personnages du Tome 2]]" in tags
    assert "[[Category:Personnages du Tome 1]]" not in tags


def test_category_tags_no_books_omits_tome_categories():
    tags = category_tags("PERSON", "principal", _labels_with_tomes(), books=[])
    assert not any("du Tome" in t for t in tags)
    tags_none = category_tags("PERSON", "principal", _labels_with_tomes(), books=None)
    assert not any("du Tome" in t for t in tags_none)


def test_category_tags_tome_categories_for_place_and_org():
    labels = _labels_with_tomes()
    place_tags = category_tags("PLACE", "principal", labels, books=["01-a"])
    assert "[[Category:Lieux du Tome 1]]" in place_tags
    org_tags = category_tags("ORG", "principal", labels, books=["01-a"])
    assert "[[Category:Organisations du Tome 1]]" in org_tags


def test_category_tags_missing_tome_label_config_skips_silently():
    # No <type>_by_tome key configured (older book yaml) -> no crash, no tags.
    labels = {"persons": "Personnages", "principal": "P", "secondary": "S",
              "locations": "L", "organizations": "O"}
    tags = category_tags("PERSON", "principal", labels, books=["01-a"])
    assert not any("Tome" in t for t in tags)


# STU-651: category/showcase label defaults follow output_language, never a
# hardcoded French Python literal. An English book renders English categories
# without spelling out every key; a French book renders French.
def test_category_labels_default_to_english():
    labels = category_labels({}, "en")
    assert labels["persons"] == "Characters"
    assert labels["principal"] == "Main characters"
    assert labels["persons_by_tome"] == "Characters of Book {n}"


def test_category_labels_default_to_french_for_french_book():
    labels = category_labels({}, "fr")
    assert labels["persons"] == "Personnages"
    assert labels["principal"] == "Personnages principaux"
    assert labels["persons_by_tome"] == "Personnages du Tome {n}"


def test_category_labels_book_override_wins_over_language_default():
    labels = category_labels({"persons_by_tome": "Book {n} Cast"}, "en")
    assert labels["persons_by_tome"] == "Book {n} Cast"


def test_english_book_renders_english_by_tome_category():
    # The STU-651 leak: an English book that does not override persons_by_tome
    # used to render "Personnages du Tome 1" among English categories.
    labels = category_labels({}, "en")
    tags = category_tags("PERSON", "principal", labels, books=["01-alice"])
    assert "[[Category:Characters of Book 1]]" in tags
    assert not any("Tome" in t for t in tags)


def test_french_book_renders_french_by_tome_category():
    labels = category_labels({}, "fr")
    tags = category_tags("PERSON", "principal", labels, books=["01-alice"])
    assert "[[Category:Personnages du Tome 1]]" in tags


def test_main_page_content_contains_title():
    pages = [
        {"title": "David Martín", "importance": "principal", "entity_type": "PERSON"},
        {"title": "Barcelone", "importance": "principal", "entity_type": "PLACE"},
        {"title": "Figurant X", "importance": "figurant", "entity_type": "PERSON"},
    ]
    labels = {
        "persons": "Personnages",
        "locations": "Lieux",
        "organizations": "Organisations",
    }
    content = main_page_content(
        book_title="Le Jeu de l'Ange",
        author="Carlos Ruiz Zafón",
        pages=pages,
        labels=labels,
        lang="fr",
    )
    assert "Le Jeu de l'Ange" in content
    assert "David Martín" in content
    assert "Barcelone" in content
    assert "Category:Personnages" in content
    assert "Category:Lieux" in content


def test_main_page_content_localizes_chrome_by_lang():
    pages = [
        {"title": "David", "importance": "principal", "entity_type": "PERSON"},
        {"title": "Barcelona", "importance": "principal", "entity_type": "PLACE"},
    ]
    labels = {"persons": "Characters", "locations": "Locations", "organizations": "Organizations"}
    en = main_page_content("The Angel's Game", "Zafón", pages, labels, lang="en")
    assert "== Main characters ==" in en
    assert "== Important locations ==" in en
    assert "== Navigation ==" in en
    assert "[[:Category:Characters|All characters]]" in en
    assert "== Statistics ==" in en
    assert "wiki pages" in en
    # category targets stay on the export.categories axis (labels), not localized here
    assert "Category:Characters" in en
    fr = main_page_content("x", "y", pages, labels, lang="fr")
    assert "== Personnages principaux ==" in fr


def test_category_tags_event():
    labels = {"events": "Événements"}
    assert category_tags("EVENT", "principal", labels) == ["[[Category:Événements]]"]


def test_main_page_lists_events_when_present():
    labels = {"persons": "Personnages", "locations": "Lieux", "organizations": "Organisations"}
    pages = [
        {"title": "Celaena", "importance": "principal", "entity_type": "PERSON"},
        {"title": "Le duel final", "importance": "principal", "entity_type": "EVENT"},
    ]
    content = main_page_content("Throne of Glass", "Sarah J. Maas", pages, labels, lang="fr")
    assert "== Événements ==" in content
    assert "[[Le duel final]]" in content


def test_main_page_links_synopsis_when_present():
    labels = {"persons": "Personnages", "locations": "Lieux", "organizations": "Organisations"}
    pages = [
        {"title": "Synopsis", "importance": "principal", "entity_type": "SYNOPSIS"},
        {"title": "Celaena", "importance": "principal", "entity_type": "PERSON"},
    ]
    content = main_page_content("Throne of Glass", "Sarah J. Maas", pages, labels, lang="fr")
    assert "[[Synopsis|Synopsis du livre]]" in content


def test_main_page_omits_synopsis_section_when_absent():
    labels = {"persons": "Personnages", "locations": "Lieux", "organizations": "Organisations"}
    pages = [{"title": "Celaena", "importance": "principal", "entity_type": "PERSON"}]
    content = main_page_content("Throne of Glass", "Sarah J. Maas", pages, labels, lang="fr")
    assert "== Synopsis ==" not in content


def test_index_limits_default_to_the_pre_config_slices():
    assert index_limits({}) == (8, 5)
    assert index_limits(None) == (8, 5)


def test_index_limits_read_export_index():
    assert index_limits({"index": {"principals_shown": 3, "places_shown": 0}}) == (3, 0)


def test_index_limits_ignore_unparseable_or_negative_values():
    assert index_limits({"index": {"principals_shown": "many", "places_shown": -1}}) == (8, 5)


def test_main_page_honours_index_limits():
    labels = {"persons": "Personnages", "locations": "Lieux", "organizations": "Organisations"}
    pages = [
        {"title": f"Perso {i}", "importance": "principal", "entity_type": "PERSON"}
        for i in range(10)
    ]
    content = main_page_content(
        "Throne of Glass", "Sarah J. Maas", pages, labels, principals_shown=2, lang="fr"
    )
    assert "[[Perso 1]]" in content
    assert "[[Perso 2]]" not in content


def test_main_page_links_collective_pages_under_navigation():
    labels = {"persons": "Personnages", "locations": "Lieux", "organizations": "Organisations"}
    pages = [
        {"title": "Celaena", "importance": "principal", "entity_type": "PERSON"},
        {"title": "Personnages mineurs", "importance": "figurant", "entity_type": "COLLATION"},
    ]
    content = main_page_content("Throne of Glass", "Sarah J. Maas", pages, labels, lang="fr")
    navigation = content.split("== Navigation ==")[1]
    assert "[[Personnages mineurs]]" in navigation.split("== Statistiques ==")[0]
def test_category_tags_omit_importance_tier_when_stance_hides_it():
    """STU-507: the tier is a pipeline ranking — publishing it as a reader
    category is a stance decision, not a default."""
    labels = {
        "persons": "Personnages",
        "principal": "Personnages principaux",
        "secondary": "Personnages secondaires",
        "locations": "Lieux",
        "organizations": "Organisations",
    }
    tags = category_tags("PERSON", "principal", labels, expose_importance_tier=False)
    assert tags == ["[[Category:Personnages]]"]


def test_main_page_omits_run_stats_when_stance_hides_pipeline_metadata():
    labels = {"persons": "Personnages", "locations": "Lieux", "organizations": "Organisations"}
    pages = [{"title": "Celaena", "importance": "principal", "entity_type": "PERSON"}]
    content = main_page_content(
        "Throne of Glass", "Sarah J. Maas", pages, labels,
        expose_pipeline_metadata=False, lang="fr",
    )
    assert "== Statistiques ==" not in content
    assert "pages wiki" not in content
    assert "== Navigation ==" in content


def test_category_tags_adds_fact_facets_from_infobox():
    labels = category_labels({}, "en")
    facts = {"status": "Deceased", "species": "Elf", "affiliation": "the Varden"}
    tags = category_tags("PERSON", "secondary", labels, facts=facts, lang="en")
    assert "[[Category:Deceased characters]]" in tags
    assert "[[Category:Species: Elf]]" in tags
    assert "[[Category:Affiliation: the Varden]]" in tags


def test_category_tags_facets_skip_unknown_status_and_missing_slots():
    labels = category_labels({}, "fr")
    tags = category_tags("PERSON", "secondary", labels, facts={"status": "Inconnu"}, lang="fr")
    assert not any("Espèce" in t or "Affiliation" in t or "Personnages décédés" in t for t in tags)
    assert "[[Category:Personnages vivants]]" in category_tags(
        "PERSON", "secondary", labels, facts={"status": "Vivant"}, lang="fr",
    )


def test_category_tags_spoiler_gated_status_adds_no_status_facet():
    from wiki_creator.spoiler_blocks import gate_infobox_spoilers

    labels = category_labels({}, "en")
    facts = gate_infobox_spoilers({"status": "Deceased"}, lang="en")
    tags = category_tags("PERSON", "secondary", labels, facts=facts, lang="en")
    assert "[[Category:Deceased characters]]" not in tags


def test_category_tags_facets_survive_hidden_importance_tier():
    labels = category_labels({}, "en")
    tags = category_tags(
        "PERSON", "principal", labels, expose_importance_tier=False,
        facts={"species": "Dragon"}, lang="en",
    )
    assert "[[Category:Main characters]]" not in tags
    assert "[[Category:Species: Dragon]]" in tags


def test_category_tags_facet_unwraps_a_linked_affiliation():
    labels = category_labels({}, "en")
    tags = category_tags(
        "PERSON", "secondary", labels,
        facts={"affiliation": "[[Court of Hearts|the Court]]"}, lang="en",
    )
    assert "[[Category:Affiliation: Court of Hearts]]" in tags
