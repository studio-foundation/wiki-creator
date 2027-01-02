"""Per-series Fandom targets against our own output (STU-2382).

Pure logic for ``scripts/fandom_targets.py``: no network, no LLM. Both sides are
read as wikitext by the same functions, so a figure means the same thing in the
Fandom column and in ours.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from statistics import median
from typing import Any

import mwparserfromhell

from wiki_creator.canonicalize import canonical_key
from wiki_creator.wikilinks import extract_link_targets

TIERS = ("principal", "secondary", "minor")
_TIER_OF_IMPORTANCE = {"principal": "principal", "secondary": "secondary", "figurant": "minor"}
_HEADING_RE = re.compile(r"^(={2,6})\s*(.+?)\s*\1\s*$", re.MULTILINE)
_NAMESPACED_LINK_RE = re.compile(r"\[\[\s*:?(?:Category|File|Image)\s*:", re.IGNORECASE)
_CATEGORY_RE = re.compile(r"\[\[\s*Category\s*:\s*([^\]|]+)", re.IGNORECASE)
_IMAGE_RE = re.compile(r"\[\[\s*(?:File|Image)\s*:|\.(?:jpe?g|png|gif|webp)\b", re.IGNORECASE)
_TITLE_SUFFIX_RE = re.compile(r"\s*\([^)]*\)\s*$")
_LIST_SPLIT_RE = re.compile(r"[\n,;*]|<br\s*/?>")


@dataclass
class Page:
    """What one wiki page shows, whoever wrote it."""

    title: str
    type: str
    slots: set[str]
    sections: set[str]
    features: set[str]
    length: int
    links: set[str]
    categories: int
    aliases: list[str] = field(default_factory=list)


@dataclass
class Entity:
    """One classified entity of ours, merged over the tomes of a series."""

    name: str
    type: str
    tier: str
    mentions: int
    keys: set[str]
    names: list[str]


def _fold(text: str) -> str:
    return " ".join(text.replace("_", " ").split()).casefold()


class Vocabulary:
    """Folds a wiki's own field names and headings onto our template tokens."""

    def __init__(self, config: Mapping[str, Any], labels: Mapping[str, str]):
        self.config = config
        self.empty = {_fold(v) for v in config["empty_values"]}
        self.ignore = re.compile(config["infobox"]["ignore"])
        tokens = {_fold(token): token for token in labels}
        self._slots = {
            etype: tokens | {_fold(s): token for token, names in config["infobox"][etype].items()
                             for s in names}
            for etype in config["types"]
        }
        self._sections = {_fold(label): token for token, label in labels.items()}
        self._sections |= {
            _fold(s): token for token, names in config["sections"].items() for s in names
        }

    def slots(self, etype: str, fields: Mapping[str, Any]) -> dict[str, list[str]]:
        """Filled slots only: an empty or "unknown" value fills nothing."""
        out: dict[str, list[str]] = defaultdict(list)
        for raw, value in fields.items():
            name, text = _fold(str(raw)), str(value).strip()
            if self.ignore.match(name) or not text or _fold(text) in self.empty:
                continue
            out[self._slots[etype].get(name, name)].append(text)
        return out

    def section(self, heading: str) -> str:
        return self._sections.get(heading, heading)


def _headings(wikitext: str) -> list[str]:
    return [
        _fold(str(mwparserfromhell.parse(m.group(2)).strip_code()))
        for m in _HEADING_RE.finditer(wikitext)
    ]


def prose_length(wikitext: str) -> int:
    """Characters a reader sees: no template, citation, file, category or heading."""
    parsed = mwparserfromhell.parse(wikitext)
    hidden = [
        *(link for link in parsed.filter_wikilinks() if _NAMESPACED_LINK_RE.match(str(link))),
        *(tag for tag in parsed.filter_tags() if str(tag.tag).strip().lower() in ("ref", "gallery")),
        *parsed.filter_headings(),
    ]
    for node in hidden:
        try:
            parsed.remove(node)
        except ValueError:  # already gone with the node that held it
            pass
    return len(" ".join(str(parsed.strip_code()).split()))


def read_page(
    title: str,
    etype: str,
    wikitext: str,
    fields: Mapping[str, Any],
    vocabulary: Vocabulary,
    tomes: Iterable[str],
    categories: int | None = None,
) -> Page:
    slots = vocabulary.slots(etype, fields)
    headings = _headings(wikitext)
    tome_names = {_fold(t) for t in tomes}
    per_tome = {
        h for h in headings
        if h in tome_names or h.removeprefix("role in ") in tome_names or re.match(r"book \d", h)
    }
    templates = {_fold(str(t.name)) for t in mwparserfromhell.parse(wikitext).filter_templates()}
    features = set()
    for name, spec in vocabulary.config["features"].items():
        excluded = set(spec.get("exclude", ()))
        if any(t.startswith(p) and t not in excluded
               for t in templates for p in spec.get("templates", ())):
            features.add(name)
    if re.search(r"<ref[\s>]", wikitext):
        features.add("citations")
    if per_tome:
        features.add("per_tome")
    if _IMAGE_RE.search(wikitext):
        features.add("image")
    return Page(
        title=title,
        type=etype,
        slots=set(slots),
        sections={vocabulary.section(h) for h in headings if h not in per_tome},
        features=features,
        length=prose_length(wikitext),
        links={canonical_key(t.split("#", 1)[0]) for t in extract_link_targets(wikitext)},
        categories=(len(set(_CATEGORY_RE.findall(wikitext)))
                    if categories is None else categories),
        aliases=[a.strip() for v in slots.get("alias", ()) for a in _LIST_SPLIT_RE.split(v)
                 if a.strip()],
    )


def page_tier(page: Page, thresholds: Mapping[str, int]) -> str:
    if page.length >= thresholds["principal"]:
        return "principal"
    return "secondary" if page.length >= thresholds["secondary"] else "minor"


def merge_rosters(
    rosters: Iterable[Iterable[Mapping[str, Any]]],
    type_map: Mapping[str, Iterable[str]],
    determiners: Iterable[str],
) -> list[Entity]:
    """One entity per canonical name over every tome. The tome that mentions an
    entity most settles its type and its name; its best tier wins. A type the
    corpus does not collect keeps our own name (``OTHER``)."""
    determiners = tuple(determiners)
    corpus_type = {ours: theirs for theirs, names in type_map.items() for ours in names}
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for roster in rosters:
        for raw in roster:
            key = canonical_key(raw["canonical_name"], determiners)
            if key and raw.get("relevant", True) and raw.get("importance") in _TIER_OF_IMPORTANCE:
                grouped[key].append(raw)
    entities = []
    for group in grouped.values():
        main = max(group, key=lambda r: r.get("total_mentions", 0))
        names = [n for r in group for n in (r["canonical_name"], *r.get("aliases", ()))]
        entities.append(Entity(
            name=main["canonical_name"],
            type=corpus_type.get(main["type"], main["type"]),
            tier=min((_TIER_OF_IMPORTANCE[r["importance"]] for r in group), key=TIERS.index),
            mentions=sum(r.get("total_mentions", 0) for r in group),
            keys={k for k in (canonical_key(n, determiners) for n in names) if k},
            names=names,
        ))
    return entities


@dataclass
class Overlap:
    exact: int
    partial: int
    missing: list[Page]
    extra: list[Entity]


def match_names(
    pages: list[Page], entities: list[Entity], determiners: Iterable[str] = ()
) -> Overlap:
    """Which wiki pages we have an entity for, and the reverse, whatever the types.

    A shared name or alias matches. Failing that, an entity belongs to the page
    whose title contains its name, or the reverse (``Nausicaä`` and ``Nausicaä
    Kraken``), when one page only does: a family name never picks a relative.
    """
    determiners = tuple(determiners)
    by_key: dict[str, set[int]] = defaultdict(set)
    for i, entity in enumerate(entities):
        for key in entity.keys:
            by_key[key].add(i)
    titles = [_TITLE_SUFFIX_RE.sub("", p.title) for p in pages]
    exact: set[int] = set()
    found: set[int] = set()
    for n, page in enumerate(pages):
        keys = {canonical_key(name, determiners) for name in (titles[n], *page.aliases)} - {""}
        hits = set().union(*(by_key.get(k, set()) for k in keys))
        if hits:
            exact.add(n)
            found |= hits

    def tokens(name: str) -> set[str]:
        return set(canonical_key(name.replace("-", " "), determiners).split())

    title_tokens = [tokens(t) for t in titles]
    partial: set[int] = set()
    for i, entity in enumerate(entities):
        if i in found:
            continue
        for names in ([entity.name], entity.names):
            folded = [t for t in map(tokens, names) if t]
            candidates = {n for n, title in enumerate(title_tokens)
                          if title and any(t <= title or title <= t for t in folded)}
            if len(candidates) == 1:
                found.add(i)
                partial |= candidates - exact
                break
    return Overlap(
        exact=len(exact),
        partial=len(partial),
        missing=[p for n, p in enumerate(pages) if n not in exact and n not in partial],
        extra=[e for i, e in enumerate(entities) if i not in found],
    )


def coverage(pages: list[Page], attribute: str) -> dict[str, float]:
    """Share of ``pages`` showing each slot, section or feature."""
    counts = Counter(item for p in pages for item in getattr(p, attribute))
    return {item: n / len(pages) for item, n in counts.items()}


def shape(pages: list[Page]) -> dict[str, float]:
    return {
        "Median length (characters)": median(p.length for p in pages),
        "Links to other pages, median": median(len(p.links) for p in pages),
        "Categories, median": median(p.categories for p in pages),
    }


@dataclass
class Gap:
    """One thing the wikis show, with its mean coverage per type of page."""

    kind: str
    item: str
    means: dict[str, float]
    wikis: int

    @property
    def rank(self) -> float:
        return max(self.means.values())


def capability_gaps(
    fandom: list[dict[str, list[Page]]],
    declared: Mapping[tuple[str, str], set[str]],
    config: Mapping[str, Any],
) -> list[Gap]:
    """What the wikis show and our templates declare no token for, most common
    first. ``fandom`` is one ``{type: pages}`` per series. ``means`` holds the
    types on which the item passes the row threshold somewhere, each averaged over
    the wikis that have the type; ``wikis`` counts the wikis where it passes."""
    gaps = []
    for kind, attribute in (("infobox", "slots"), ("section", "sections"),
                            ("feature", "features")):
        floor = config["min_coverage"].get(kind, config["min_coverage"]["section"])
        means: dict[str, dict[str, float]] = defaultdict(dict)
        spread: dict[str, set[int]] = defaultdict(set)
        for etype in config["types"]:
            shares = {n: coverage(s[etype], attribute) for n, s in enumerate(fandom) if s.get(etype)}
            for item in set().union(*shares.values()) - declared[etype, kind]:
                passing = {n for n, share in shares.items() if share.get(item, 0) >= floor}
                if passing:
                    spread[item] |= passing
                    means[item][etype] = sum(s.get(item, 0) for s in shares.values()) / len(shares)
        gaps += [Gap(kind, item, means[item], len(spread[item])) for item in means]
    return sorted(gaps, key=lambda g: (-g.rank, g.kind, g.item))
