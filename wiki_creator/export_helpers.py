# wiki_creator/export_helpers.py
"""Helper functions for wiki export — pure logic, no I/O."""
from __future__ import annotations

import hashlib
import re

from wiki_creator import entity_taxonomy
from wiki_creator.entity_status import DEFAULT_STATUS, STATUS_VALUES
from wiki_creator.page_templates import chrome_label, slot_label
from wiki_creator.tome_labels import tome_number

# Filesystem filename components cap at 255 bytes on every filesystem this
# project writes to; an event page's title is its full grounded description
# (STU-502, no LLM naming), which is unbounded. 200 leaves headroom for the
# ".wiki" suffix and the type-disambiguation label naming.py can append.
_MAX_FILENAME_CHARS = 200


def page_filename(canonical_name: str) -> str:
    """Convert canonical name to wiki filename (spaces → underscores, slashes removed).

    Hard-capped: a name past the limit is truncated with a content hash
    appended, so two long names differing only past the cutoff stay distinct.
    """
    name = canonical_name.replace(" ", "_")
    name = name.replace("/", "_")
    if len(name) > _MAX_FILENAME_CHARS:
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
        name = f"{name[:_MAX_FILENAME_CHARS - 9]}_{digest}"
    return name


# STU-651: importance and per-tome category labels default via the output_language
# pack's `chrome` — the per-type ones via its `category_defaults`. So a book need
# not spell out every key for its wiki to stay in one language.
_IMPORTANCE_TOME_KEYS = (
    "principal",
    "secondary",
    "persons_by_tome",
    "locations_by_tome",
    "organizations_by_tome",
)
# STU-786: fact facets, from the pipeline-owned infobox slots.
_FACET_STATUSES = tuple(v for v in STATUS_VALUES if v != DEFAULT_STATUS)
_FACET_KEYS = (
    *(f"persons_{status}" for status in _FACET_STATUSES),
    "persons_by_species",
    "persons_by_affiliation",
)


def category_labels(labels_cfg: dict | None, lang: str, base: dict | None = None) -> dict:
    """Build the export category/showcase label dict: each key defaults to the
    ``lang`` template pack's value (STU-651), overridable per book via
    ``export.categories.labels``."""
    cfg = labels_cfg or {}
    labels = {key: cfg.get(key) or chrome_label(key, lang) for key in _IMPORTANCE_TOME_KEYS + _FACET_KEYS}
    for etype in entity_taxonomy.declared_types(base):
        cat_key = entity_taxonomy.category_key(etype, base)
        if cat_key and cat_key not in labels:
            labels[cat_key] = cfg.get(cat_key) or entity_taxonomy.category_default(etype, lang)
    return labels


def category_tags(
    entity_type: str,
    importance: str,
    labels: dict,
    books: list[str] | None = None,
    expose_importance_tier: bool = True,
    facts: dict | None = None,
    lang: str = "en",
) -> list[str]:
    """Return list of [[Category:X]] tags for a page, including one per-tome
    provenance category (STU-486) per entry in ``books`` (EntityRecord.books).
    ``books`` empty/omitted → no per-tome categories (registry absent or
    pre-multi-tome artifact).

    Category key, default label, per-tome key and whether the type carries
    importance-tier categories all come from base.yaml#entity_types.export
    (STU-505).

    ``expose_importance_tier`` (STU-507): the tier is a pipeline ranking, not a
    fact of the fiction — False drops the principal/secondary categories.

    ``facts`` (STU-786) is the page's rendered infobox: its status, species and
    affiliation slots each add a facet category. A spoiler-gated status matches
    no status label, so spoiler mode adds no status category."""
    tags = []
    cat_key = entity_taxonomy.category_key(entity_type)
    if cat_key:
        label = labels.get(cat_key) or entity_taxonomy.category_default(entity_type)
        if label:
            tags.append(f"[[Category:{label}]]")
        if (
            entity_taxonomy.exposes_importance_categories(entity_type)
            and expose_importance_tier
            and importance in ("principal", "secondary")
        ):
            tags.append(f"[[Category:{labels[importance]}]]")

    tome_key = entity_taxonomy.tome_label_key(entity_type)
    if tome_key:
        template = labels.get(tome_key, "")
        for book_id in books or []:
            if book_id and template:
                tags.append(f"[[Category:{template.format(n=tome_number(book_id))}]]")
    tags.extend(_facet_tags(facts or {}, labels, lang))
    return tags


# A category name cannot hold a link: keep the link's target page.
_LINK_RE = re.compile(r"\[\[([^|\]]+)(?:\|[^\]]*)?\]\]")


def _facet_tags(facts: dict, labels: dict, lang: str) -> list[str]:
    tags = []
    status_by_label = {chrome_label(f"status_{v}", lang): v for v in _FACET_STATUSES}
    status = status_by_label.get(facts.get("status"))
    status_cat = labels.get(f"persons_{status}") if status else None
    if status_cat:
        tags.append(f"[[Category:{status_cat}]]")
    for token, key in (("species", "persons_by_species"), ("affiliation", "persons_by_affiliation")):
        value = _LINK_RE.sub(r"\1", facts.get(token) or "").strip()
        if value and labels.get(key):
            tags.append(f"[[Category:{labels[key].format(**{token: value})}]]")
    return tags


# An editorial choice, so it belongs in book YAML `export.index`, not in a
# slice (STU-511).
DEFAULT_PRINCIPALS_SHOWN = 8
DEFAULT_PLACES_SHOWN = 5


def index_limits(export_cfg: dict | None) -> tuple[int, int]:
    """(principals_shown, places_shown) from `export.index`. 0 empties a
    section; a negative or unparseable value falls back to the default."""
    cfg = (export_cfg or {}).get("index") or {}

    def _limit(key: str, default: int) -> int:
        try:
            value = int(cfg.get(key, default))
        except (TypeError, ValueError):
            return default
        return value if value >= 0 else default

    return (
        _limit("principals_shown", DEFAULT_PRINCIPALS_SHOWN),
        _limit("places_shown", DEFAULT_PLACES_SHOWN),
    )


def main_page_content(
    book_title: str,
    author: str,
    pages: list[dict],
    labels: dict | None = None,
    principals_shown: int = DEFAULT_PRINCIPALS_SHOWN,
    places_shown: int = DEFAULT_PLACES_SHOWN,
    expose_pipeline_metadata: bool = True,
    *,
    lang: str,
) -> str:
    """Generate Main_Page.wiki content from pipeline data.

    ``expose_pipeline_metadata`` (STU-507): the page counts describe the run, not
    the fiction — False drops the Statistiques block.

    Headings, navigation link text and statistics labels follow ``lang`` (the
    wiki's ``output_language``, STU-514) — only the ``[[:Category:X]]`` targets
    stay on the separate ``export.categories`` axis carried by ``labels``."""
    persons = [p for p in pages if p["entity_type"] == "PERSON"]
    places = [p for p in pages if p["entity_type"] == "PLACE"]
    orgs = [p for p in pages if p["entity_type"] == "ORG"]
    events = [p for p in pages if p["entity_type"] == "EVENT"]
    synopsis = next((p for p in pages if p.get("entity_type") == "SYNOPSIS"), None)
    collations = [p for p in pages if p.get("entity_type") == "COLLATION"]

    principals = [p for p in persons if p["importance"] == "principal"][:principals_shown]
    major_places = [p for p in places if p["importance"] == "principal"][:places_shown]

    # STU-734: an absent label falls back to the type's ``lang`` default, never to a
    # French literal — the series hub already resolved it this way.
    labels = labels or {}
    persons_label = labels.get("persons") or entity_taxonomy.category_default("PERSON", lang)
    locations_label = labels.get("locations") or entity_taxonomy.category_default("PLACE", lang)
    orgs_label = labels.get("organizations") or entity_taxonomy.category_default("ORG", lang)

    lines = [
        f"= {book_title} =",
        f"''{author}''",
        "",
    ]
    if synopsis is not None:
        lines += [
            f"== {chrome_label('synopsis', lang)} ==",
            f"* [[{synopsis['title']}|{chrome_label('synopsis_link', lang)}]]",
            "",
        ]
    lines += [
        f"== {chrome_label('main_characters', lang)} ==",
    ]
    for p in principals:
        lines.append(f"* [[{p['title']}]]")
    lines += [
        "",
        f"== {chrome_label('main_locations', lang)} ==",
    ]
    for p in major_places:
        lines.append(f"* [[{p['title']}]]")
    if events:
        lines += ["", f"== {slot_label('events', lang)} ==", ]
        for p in events:
            lines.append(f"* [[{p['title']}]]")
    lines += [
        "",
        f"== {chrome_label('navigation', lang)} ==",
        f"* [[:Category:{persons_label}|{chrome_label('all_characters', lang)}]]",
        f"* [[:Category:{locations_label}|{chrome_label('all_locations', lang)}]]",
        f"* [[:Category:{orgs_label}|{chrome_label('all_organizations', lang)}]]",
    ]
    # Collective pages (STU-511) carry no category — Navigation is their only entry point.
    lines += [f"* [[{p['title']}]]" for p in collations]
    if expose_pipeline_metadata:
        lines += [
            "",
            f"== {chrome_label('statistics', lang)} ==",
            f"* {len(pages)} {chrome_label('stat_pages', lang)}",
            f"* {len(persons)} {chrome_label('stat_characters', lang)}",
            f"* {len(places)} {chrome_label('stat_locations', lang)}",
            f"* {len(orgs)} {chrome_label('stat_organizations', lang)}",
        ]
    return "\n".join(lines)
