"""Does the coref-resolved text put pronoun-only facts in front of the verdict agents?

For every fact in `gold.json`, whose paragraph never names its character, asks
whether production retrieval returns that paragraph without and with
`chapters_resolved.json`, and which step lost it when it does not.
Needs `corpus/` from `build_corpus.py`; no model, no network.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from wiki_creator import book_search  # noqa: E402
from wiki_creator.lang import load_lang_config  # noqa: E402
from wiki_creator.roster import fold_typography  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOTS = ("status", "affiliation", "species")
COREF_MAX_CHARS = {"corpus": 8000}


def paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text)]


def locate(chapters: dict[str, str], fact: dict) -> tuple[str, int]:
    """The (chapter id, paragraph index) holding a fact's anchor; it must be unique."""
    needle = fold_typography(fact["anchor"])
    found = [
        (chapter_id, index)
        for chapter_id, text in chapters.items()
        if chapter_id.startswith(fact["chapter"])
        for index, paragraph in enumerate(paragraphs(text))
        if needle in fold_typography(paragraph)
    ]
    if len(found) != 1:
        raise ValueError(f"anchor {fact['anchor']!r} found {len(found)} times")
    return found[0]


def names(text: str, surfaces: list[str]) -> bool:
    return bool(book_search._surface_pattern(surfaces).search(fold_typography(text)))


def searched(chapters: dict[str, str], surfaces: list[str], paragraph: str) -> bool:
    """`search_chapters`, one query per surface, returns text from the paragraph."""
    return any(
        hit["text"] in paragraph or paragraph in hit["text"]
        for surface in surfaces
        for hit in book_search.search_chapters(chapters, surface)
    )


def windowed(text: str, surfaces: list[str]) -> str:
    """The paragraph as a passage carries it, cut to `MAX_PASSAGE_CHARS`."""
    match = book_search._surface_pattern(surfaces).search(fold_typography(text))
    return book_search._passage(text, match.start()) if match else text


def outcome(original, resolved, surfaces, where, passages, cap=float("inf")) -> str:
    """`hit`, or the step that lost the paragraph."""
    chapter_id, index = where
    after = windowed(paragraphs(resolved[chapter_id])[index], surfaces)
    if any(p["chapter"] == chapter_id and p["text"] == after for p in passages):
        return "hit"
    if not names(after, surfaces):
        offset = original[chapter_id].find(paragraphs(original[chapter_id])[index])
        return "past the coref cap" if offset >= cap else "not linked by coref"
    pattern = book_search._surface_pattern(surfaces)
    kept = {
        text
        for _, cid, found in book_search._chapter_hits(original, resolved, pattern)
        if cid == chapter_id
        for _, text in found
    }
    return "over the token budget" if after in kept else "dropped as a duplicate"


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    corpus = HERE / (args[0] if args else "corpus")
    cap = COREF_MAX_CHARS.get(corpus.name, float("inf"))
    original, resolved = book_search.chapter_variants(corpus)
    gold = json.loads((HERE / "gold.json").read_text(encoding="utf-8"))
    roster = gold["roster"]
    markers = {s: load_lang_config("en")[f"{s}_markers"] for s in SLOTS}
    for chapter_id in original:
        if len(paragraphs(original[chapter_id])) != len(paragraphs(resolved[chapter_id])):
            sys.exit(f"{chapter_id}: coref changed the paragraph count")

    def picked(name, resolved_text, slot):
        return book_search.select_passages(
            original, resolved_text, name, roster[name], markers[slot]
        )

    print("entity | reference | anchor | status outcome | search with | relation with")
    totals = {}
    for fact in gold["facts"]:
        name = fact["entity"]
        surfaces = roster[name]
        where = locate(original, fact)
        chapter_id, index = where
        before, after = (paragraphs(c[chapter_id])[index] for c in (original, resolved))
        if names(before, surfaces):
            sys.exit(f"{name}: {fact['anchor']!r} names the character, not a pronoun-only fact")
        partners = {n: s for n, s in roster.items() if n != name}
        row = {
            "search off": searched(original, surfaces, before),
            "search on": searched(resolved, surfaces, after),
        }
        for slot in SLOTS:
            row[f"{slot} off"] = any(
                p["chapter"] == chapter_id and p["text"] == before for p in picked(name, {}, slot)
            )
            result = outcome(original, resolved, surfaces, where, picked(name, resolved, slot), cap)
            row[f"{slot} on"] = result == "hit"
            if slot == "status":
                reason = result
        shown = (before, windowed(after, surfaces))
        for label, variant in (("off", {}), ("on", resolved)):
            gaps = book_search.select_gap_passages(original, variant, name, surfaces, partners)
            row[f"relation {label}"] = any(
                p["chapter"] == chapter_id and p["text"] in shown for p in gaps
            )
        for key, value in row.items():
            totals.setdefault(key, []).append(value)
        totals.setdefault("reason", []).append(reason)
        print(f"{name} | {fact['reference']} | {fact['anchor']} | {reason} | "
              f"search {row['search on']} | relation {row['relation on']}")
        if reason != "past the coref cap":
            print("     ", after[:300])

    print()
    for key, values in totals.items():
        if key == "reason":
            print({r: values.count(r) for r in dict.fromkeys(values)})
        else:
            print(f"{key}: {sum(values)}/{len(values)}")

    print("\npassages per character (status slot): off, on, added, displaced")
    for name in roster:
        off, on = picked(name, {}, "status"), picked(name, resolved, "status")
        added = [p for p in on if p not in off]
        lost = [p for p in off if p not in on]
        print(f"{name}: {len(off)} {len(on)} +{len(added)} -{len(lost)}")
        if "--added" in sys.argv:
            for p in added:
                print(f"    [{p['chapter'].split('#')[0]}] {p['text'][:400]}")


if __name__ == "__main__":
    main()
