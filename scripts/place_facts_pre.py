#!/usr/bin/env python3
"""Pre-step of the place-facts split (STU-784): build the fan-out items.

Script executor interface: reads JSON from stdin, writes JSON to stdout.

The entity trio's shape (see `entity_affiliation_pre.py`), over the PLACE roster:
one item per place, carrying its identity and the passages
`book_search.select_passages` picked for it, plus those that give a person a
ruler's title without naming the place (STU-2263).

Input:  { "additional_context": "<book yaml>" }
Output: { "book_title", "entities", "prompt_fingerprint", "needs_verdict" }
"""

import sys
from pathlib import Path

import yaml

from scripts.place_facts import ARTIFACT, place_rows
from wiki_creator import studio_io
from wiki_creator.book_search import (
    chapter_variants,
    covering_passages,
    load_chapters,
    select_passages,
)
from wiki_creator.lang import book_language, load_lang_config
from wiki_creator.place_facts import titled_surfaces
from wiki_creator.registry import Registry

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_AGENT_YAML = PROJECT_ROOT / ".studio" / "agents" / "place-facts.agent.yaml"


def main() -> None:
    payload = studio_io.read_payload()
    ctx = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    paths = studio_io.paths_from_payload(payload)

    registry = Registry.load_from_processing(paths.processing)
    rows = place_rows(registry) if registry else []
    skip = None
    if registry is None:
        skip = f"registry.json not found in {paths.processing}"
    elif not rows:
        skip = "no PLACE entity with context"
    elif not load_chapters(paths.processing):
        skip = f"chapters.json not found in {paths.processing}"
    if skip:
        print(f"[place-facts] {skip} — no place renders its facts", file=sys.stderr)
        (paths.processing / ARTIFACT).unlink(missing_ok=True)
        studio_io.write_output(
            {"book_title": "", "entities": [], "prompt_fingerprint": "", "needs_verdict": False}
        )
        return

    lang = load_lang_config(book_language(ctx), allow_en_fallback=True)
    original, resolved = chapter_variants(paths.processing)
    titled = covering_passages(
        original,
        [
            titled_surfaces([r.canonical_name, *r.aliases], lang.get("ruler_titles", []))
            for r in registry.entities
            if r.entity_type == "PERSON"
        ],
    )
    markers = lang.get("place_fact_markers", [])
    studio_io.write_output(
        {
            "book_title": str(ctx.get("title") or paths.processing.name),
            "entities": [
                {
                    **row,
                    "passages": select_passages(
                        original, resolved, row["name"], row["aliases"], markers, extra=titled
                    ),
                }
                for row in rows
            ],
            "prompt_fingerprint": studio_io.prompt_fingerprint(
                [_AGENT_YAML, paths.processing / "chapters.json"], {}
            ),
            "needs_verdict": True,
        }
    )


if __name__ == "__main__":
    main()
