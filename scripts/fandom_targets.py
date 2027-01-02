#!/usr/bin/env python3
"""fandom-targets: each series' Fandom wiki against our latest output (STU-2382).

Deterministic, no LLM and no network. Reads the scraped corpus
(``scripts/scrape_fandom_bulk.py``) and, for the same series, two artifacts of
ours: the classified entity rosters of every tome (names, types, tiers) and the
most recently exported wikitext (everything a page shows). Either may be absent:
the Fandom target is still written and our column says so.

    python scripts/fandom_targets.py
    python scripts/fandom_targets.py --corpus <dir> --library <dir> --date 2027-01-02

Writes ``docs/fandom-targets-<date>.md``. Names and figures only, never page text.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import mwparserfromhell
import yaml

from wiki_creator import entity_taxonomy
from wiki_creator.canonicalize import canonical_key
from wiki_creator.fandom_targets import (
    TIERS,
    Entity,
    Page,
    Vocabulary,
    capability_gaps,
    coverage,
    match_names,
    merge_rosters,
    page_tier,
    read_page,
    shape,
)
from wiki_creator.lang import load_lang_config
from wiki_creator.page_templates import load_base_template, load_lang_template

ROOT = Path(__file__).resolve().parent.parent
ABSENT = "absent"
TYPE_LABELS = {"PERSON": "Person", "PLACE": "Place", "ORG": "Organization"}
MAX_NAMES = 10
MAX_GAPS = 12
LOCAL_HABIT = 0.10


@dataclass
class Ours:
    entities: list[Entity] = field(default_factory=list)
    roster_sources: list[tuple[str, str]] = field(default_factory=list)
    pages: list[Page] = field(default_factory=list)
    page_source: tuple[str, str] | None = None


def _day(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).date().isoformat()


def load_fandom(path: Path, vocabulary: Vocabulary, tomes: list[str]) -> tuple[list[Page], int, str]:
    """Article pages, the count of category listings scraped among them, and the scrape date."""
    pages, listings, scraped = [], 0, ""
    with open(path, encoding="utf-8") as f:
        for line in f:
            raw = json.loads(line)
            scraped = max(scraped, raw["scraped_at"][:10])
            if raw["page_title"].startswith("Category:"):
                listings += 1
                continue
            pages.append(read_page(
                raw["page_title"], raw["entity_type"], raw["raw_wikitext"],
                raw["infobox_fields"], vocabulary, tomes, len(raw["categories"]),
            ))
    return pages, listings, scraped


def _infobox_of(wikitext: str, templates: dict[str, str]) -> tuple[str, dict[str, str]] | None:
    for template in mwparserfromhell.parse(wikitext).filter_templates():
        etype = templates.get(str(template.name).strip())
        if etype:
            return etype, {str(p.name).strip(): str(p.value).strip() for p in template.params}
    return None


def latest_export(series_dir: Path) -> Path | None:
    """The series wiki when one was exported, else the last tome exported."""
    exports: dict[Path, float] = {}
    for subdir in entity_taxonomy.subdirs():
        for page in series_dir.glob(f"output/*/{subdir}/*.wiki"):
            export = page.parent.parent
            exports[export] = max(exports.get(export, 0), page.stat().st_mtime)
    series_wiki = series_dir / "output" / "_series"
    if series_wiki in exports:
        return series_wiki
    return max(exports, key=lambda e: (exports[e], e.name), default=None)


def load_ours(
    series_dir: Path, vocabulary: Vocabulary, tomes: list[str], type_map: dict[str, list[str]],
    determiners: list[str],
) -> Ours:
    ours = Ours()
    rosters = []
    for path in sorted(series_dir.glob("processing_output/*/entities_classified.json")):
        rosters.append(json.loads(path.read_text(encoding="utf-8"))["entities"])
        ours.roster_sources.append((path.parent.name, _day(path)))
    ours.entities = merge_rosters(rosters, type_map, determiners)

    export = latest_export(series_dir)
    if export is None:
        return ours
    templates = {
        name: theirs for theirs, names in type_map.items() for t in names
        if (name := entity_taxonomy.infobox_template_name(t))
    }
    days = []
    for subdir in entity_taxonomy.subdirs():
        for path in sorted((export / subdir).glob("*.wiki")):
            wikitext = path.read_text(encoding="utf-8")
            infobox = _infobox_of(wikitext, templates)
            if infobox is None:
                continue
            etype, fields = infobox
            title = path.stem.replace("_", " ")
            ours.pages.append(read_page(title, etype, wikitext, fields, vocabulary, tomes))
            days.append(_day(path))
    if ours.pages:
        ours.page_source = (export.name, max(days))
    return ours


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    align = ["---"] * 2 + ["---:"] * (len(header) - 2)
    return ["| " + " | ".join(r) + " |" for r in (header, align, *rows)] + [""]


def _number(value: float) -> str:
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


def _count_row(etype: str, measure: str, theirs: float | None, ours: float | None) -> list[str]:
    return [
        TYPE_LABELS[etype], measure,
        ABSENT if theirs is None else _number(theirs),
        ABSENT if ours is None else _number(ours),
        "" if theirs is None or ours is None else f"{'+' if ours > theirs else ''}{_number(ours - theirs)}",
    ]


def _share_rows(
    etype: str, theirs: dict[str, float], ours: dict[str, float] | None,
    declared: list[str], floor: float, label,
) -> list[list[str]]:
    items = set(declared) | {i for i, s in theirs.items() if s >= floor} | set(ours or ())
    rows = []
    for item in sorted(items, key=lambda i: (-theirs.get(i, 0), i)):
        fandom = theirs.get(item, 0)
        row = [TYPE_LABELS[etype], label(item), f"{fandom:.0%}"]
        if ours is None:
            row += [ABSENT, ""]
        else:
            mine = ours.get(item, 0)
            row += [f"{mine:.0%}", f"{round(mine * 100) - round(fandom * 100):+d} pts"]
        rows.append([*row, "yes" if item in declared else "no"])
    return rows


def _by_type(pages: list[Page]) -> dict[str, list[Page]]:
    return {t: [p for p in pages if p.type == t] for t in TYPE_LABELS}


def _sources(ours: Ours) -> list[str]:
    lines = []
    if ours.roster_sources:
        days = sorted({d for _, d in ours.roster_sources})
        tomes = ", ".join(f"`{t}`" for t, _ in ours.roster_sources)
        lines.append(f"- **Our entities:** the classified rosters of {len(ours.roster_sources)} "
                     f"tome(s) ({tomes}), written {' to '.join(dict.fromkeys((days[0], days[-1])))}.")
    else:
        lines.append("- **Our entities:** absent, no tome of this series has a classified roster.")
    if ours.page_source:
        name, day = ours.page_source
        per_type = ", ".join(f"{len(p)} {TYPE_LABELS[t].lower()}"
                             for t, p in _by_type(ours.pages).items() if p)
        line = f"- **Our pages:** `output/{name}`, {len(ours.pages)} page(s) ({per_type}), written {day}."
        if len(ours.pages) < len(ours.entities) / 2:
            line += (" This export is a slice, not a book run: read its rates as examples, "
                     "not as our level.")
        lines.append(line)
    else:
        lines.append("- **Our pages:** absent, no export exists for this series.")
    return lines


def render_series(
    spec: dict, pages: list[Page], listings: int, ours: Ours,
    vocabulary: Vocabulary, declared: dict[tuple[str, str], list[str]],
    labels: dict[str, str], determiners: list[str],
) -> list[str]:
    config = vocabulary.config
    theirs, mine = _by_type(pages), _by_type(ours.pages)
    types = [t for t in TYPE_LABELS if theirs[t]]
    out = [f"## {spec['title']}", "",
           f"- **Fandom:** `{spec['wiki']}`, {len(pages) + listings} pages"
           + (f", of which {listings} are category listings left out of every rate below"
              if listings else "") + ".",
           *_sources(ours), ""]

    rows = []
    for t in TYPE_LABELS:
        tiers = Counter(page_tier(p, config["tiers"]) for p in theirs[t])
        roster = [e for e in ours.entities if e.type == t] if ours.roster_sources else None
        mine_tiers = Counter(e.tier for e in roster or ())
        known = bool(theirs[t])
        rows.append(_count_row(t, "Pages", len(theirs[t]) if known else None,
                               None if roster is None else len(roster)))
        for tier in TIERS if known or roster else ():
            rows.append(_count_row(t, f"Pages, {tier}", tiers[tier] if known else None,
                                   None if roster is None else mine_tiers[tier]))
        if known or mine[t]:
            fandom_shape = shape(theirs[t]) if known else {}
            our_shape = shape(mine[t]) if mine[t] else {}
            for measure in fandom_shape or our_shape:
                rows.append(_count_row(t, measure, fandom_shape.get(measure), our_shape.get(measure)))
    out += ["### Pages", "", *_table(["Type", "Measure", "Fandom", "Us", "Gap"], rows)]

    def heading(item: str) -> str:
        return labels.get(item) or item.capitalize()

    def feature(item: str) -> str:
        return config["features"][item]["label"]

    for title, kind, attribute, label in (
        ("Infobox fill rate", "infobox", "slots", heading),
        ("Sections, share of pages", "section", "sections", heading),
        ("Page mechanics, share of pages", "feature", "features", feature),
    ):
        rows = []
        for t in types:
            floor = config["min_coverage"].get(kind, 0)
            rows += _share_rows(t, coverage(theirs[t], attribute),
                                coverage(mine[t], attribute) if mine[t] else None,
                                declared[t, kind], floor, label)
        header = ["Type", "Item", "Fandom", "Us", "Gap", "In our template"]
        if kind == "feature":
            header, rows = header[:-1], [r[:-1] for r in rows]
        out += [f"### {title}", "", *_table(header, rows)]

    out += ["### Names", ""]
    if not ours.roster_sources:
        return out + [f"Our column is {ABSENT}: {len(pages)} wiki names with nothing to compare.", ""]
    overlap = match_names(pages, ours.entities, determiners)
    inbound = Counter(link for p in pages for link in p.links)
    rows = []
    for t in TYPE_LABELS:
        missing = sum(p.type == t for p in overlap.missing)
        extra = sum(e.type == t for e in overlap.extra)
        rows.append([TYPE_LABELS[t], _number(len(theirs[t])), _number(len(theirs[t]) - missing),
                     _number(missing), _number(sum(e.type == t for e in ours.entities)), _number(extra)])
    out += _table(["Type", "Wiki pages", "Also ours", "Absent from ours", "Our entities",
                   "Absent from the corpus"], rows)
    top_missing = sorted(overlap.missing, key=lambda p: (-inbound[canonical_key(p.title)], p.title))
    top_extra = sorted((e for e in overlap.extra if e.type in TYPE_LABELS),
                       key=lambda e: (-e.mentions, e.name))
    out += [
        f"{overlap.exact} wiki pages match on a name or an alias, {overlap.partial} on a name "
        "contained in the other. Absent from the corpus is not absent from the wiki: the scrape "
        "follows one category per type.", "",
        "- **Absent from ours, most linked first:** "
        + ", ".join(p.title for p in top_missing[:MAX_NAMES]) + ".",
        "- **Absent from the corpus, most mentioned first:** "
        + ", ".join(e.name for e in top_extra[:MAX_NAMES]) + ".",
    ]
    untyped = Counter(e.type for e in ours.entities if e.type not in TYPE_LABELS)
    if untyped:
        kinds = ", ".join(f"{n} {t}" for t, n in sorted(untyped.items()))
        out.append(f"- **Outside the table**, types the corpus does not collect: {kinds}.")
    return out + [""]


def render_gaps(
    fandom: list[dict[str, list[Page]]], declared: dict[tuple[str, str], list[str]],
    config: dict, labels: dict[str, str],
) -> list[str]:
    features = config["features"]
    gaps = capability_gaps(fandom, {k: set(v) for k, v in declared.items()}, config)
    beyond = set(config["out_of_scope"]) | {
        f for f, spec in features.items() if spec["status"] == "out_of_scope"}

    def name(gap) -> str:
        return features[gap.item]["label"] if gap.kind == "feature" else \
            labels.get(gap.item) or gap.item.capitalize()

    def where(gap) -> str:
        return ", ".join(f"{TYPE_LABELS[t].lower()} {mean:.0%}" for t, mean in gap.means.items())

    answerable = [g for g in gaps if g.item not in beyond]
    rows = []
    for rank, gap in enumerate([g for g in answerable if g.wikis > 1][:MAX_GAPS], 1):
        spec = features[gap.item] if gap.kind == "feature" else {}
        rows.append([
            str(rank), name(gap), gap.kind, where(gap), f"{gap.wikis} of {len(fandom)}",
            spec.get("status", "missing").upper(),
            spec.get("note") or config["notes"].get(gap.item, ""),
        ])
    lines = ["| # | Gap | Kind | Mean coverage | Wikis | Verdict | Note |",
             "|---:|---|---|---|---:|---|---|",
             *("| " + " | ".join(r) + " |" for r in rows), ""]
    local = [g for g in answerable if g.wikis == 1 and g.rank >= LOCAL_HABIT]
    for intro, group in (
        (f"Common on one of these wikis only, at {LOCAL_HABIT:.0%} or more in the mean", local),
        ("Out of scope, the book text does not hold them", [g for g in gaps if g.item in beyond]),
    ):
        lines += [f"{intro}: " + "; ".join(f"{name(g)} ({g.kind}, {where(g)})" for g in group)
                  + ".", ""]
    return lines


def build_report(corpus: Path, library: Path, config: dict, day: str) -> tuple[str, dict[str, int]]:
    template_labels = load_lang_template("en")["labels"]
    labels = {**template_labels, **config["labels"]}
    determiners = load_lang_config("en")["determiners"]
    vocabulary = Vocabulary(config, template_labels)
    base = load_base_template()["entity_types"]
    declared = {
        (t, kind): list(dict.fromkeys(
            slot["token"] for name in names for slot in base[name][key]))
        for t, names in config["types"].items()
        for kind, key in (("infobox", "infobox"), ("section", "sections"))
    }
    declared |= {(t, "feature"): [] for t in config["types"]}

    counts, chapters, fandom, scraped, summary = {}, [], [], "", []
    for spec in config["series"]:
        path = corpus / spec["wiki"] / "lora_dataset_fandom.jsonl"
        pages, listings, last = load_fandom(path, vocabulary, spec["tomes"])
        scraped = max(scraped, last)
        counts[spec["wiki"]] = len(pages) + listings
        found = sorted(library.glob(f"*/{spec['series']}"))
        ours = load_ours(found[0], vocabulary, spec["tomes"], config["types"], determiners) \
            if found else Ours()
        fandom.append(_by_type(pages))
        summary.append([
            spec["title"], f"`{spec['wiki']}`", _number(len(pages) + listings),
            _number(len(ours.entities)) if ours.roster_sources else ABSENT,
            _number(len(ours.pages)) if ours.page_source else ABSENT,
        ])
        chapters += render_series(spec, pages, listings, ours, vocabulary, declared, labels,
                                  determiners)

    tiers = config["tiers"]
    lines = [
        f"# Fandom Targets per Series ({day})", "",
        "What each series' Fandom wiki holds, next to our latest output for that series. "
        "Written by `scripts/fandom_targets.py`, no LLM and no network. Companion to "
        "[fandom-corpus-stats-2026-08-02.md](fandom-corpus-stats-2026-08-02.md) and "
        "[fandom-vs-wiki-creator-capability-gap-2026-08-02.md]"
        "(fandom-vs-wiki-creator-capability-gap-2026-08-02.md), which average over the corpus.", "",
        "## Summary", "",
        *_table(["Series", "Wiki", "Fandom pages", "Our entities", "Our exported pages"], summary),
        "## How to read it", "",
        f"- **Corpus:** scraped up to {scraped}. It holds person, place and organization pages with "
        "at least 200 characters of body, so not the whole wiki. Object pages were never collected "
        "and our taxonomy has no object type, so objects have no target here. A type marked absent on the Fandom side was not scraped for that wiki, which "
        "says nothing about the wiki.",
        "- **Us, pages and tiers:** the entities our classification kept, one per name over every "
        "tome, whose type the corpus collects or not. It is the most pages a full run could write, not a count of pages written. Factions "
        "count as organizations.",
        "- **Us, everything else:** the exported wikitext, read by the same code as the Fandom "
        "wikitext. Absent means no page of that type was ever exported.",
        f"- **Fandom tier:** a wiki has none, so the length of the prose stands in: principal from "
        f"{tiers['principal']:,} characters, secondary from {tiers['secondary']:,}, minor below. The "
        "cuts sit between the lengths our own person pages reach by tier on a full run. Our tier comes "
        "from mentions in the book, so the two columns agree on a count, not on who is in it.",
        "- **Fill rate:** pages whose field holds a value, over every page of the type, with or "
        "without an infobox. \"Unknown\" counts as empty.",
        f"- **Rows:** every token our template declares, plus what the wiki shows on at least "
        f"{config['min_coverage']['infobox']:.0%} of its pages for a field and "
        f"{config['min_coverage']['section']:.0%} for a section.", "",
        *chapters,
        "## Remaining gaps", "",
        "What the wikis show and no token of ours renders, ranked like the August audit: coverage "
        "first, and only what the book text can answer. Coverage is the mean over the wikis that "
        "have the type. An item has to pass the row threshold on two wikis to be ranked.", "",
        *render_gaps(fandom, declared, config, labels),
    ]
    return "\n".join(lines).rstrip() + "\n", counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--corpus", type=Path, default=ROOT / "processing_output/fandom_corpus")
    parser.add_argument("--library", type=Path, default=ROOT / "library")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_suffix(".yaml"))
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--out", type=Path, help="default: docs/fandom-targets-<date>.md")
    args = parser.parse_args(argv)
    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    report, counts = build_report(args.corpus, args.library, config, args.date)
    out = args.out or ROOT / "docs" / f"fandom-targets-{args.date}.md"
    out.write_text(report, encoding="utf-8")
    for wiki, count in counts.items():
        print(f"[fandom-targets] {wiki}: {count} pages", file=sys.stderr)
    print(f"[fandom-targets] wrote {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
