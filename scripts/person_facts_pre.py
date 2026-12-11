#!/usr/bin/env python3
"""Pre-step of the person-facts split (STU-783): build the fan-out items.

Script executor interface: reads JSON from stdin, writes JSON to stdout.

The entity trio's shape (see `entity_affiliation_pre.py`), over the PERSON roster:
one item per character, carrying its identity and the passages
`book_search.select_passages` picked for it.

Input:  { "additional_context": "<book yaml>" }
Output: { "book_title", "entities", "prompt_fingerprint", "needs_verdict" }
"""

import sys
from pathlib import Path

import yaml

from scripts.person_facts import ARTIFACT, person_rows
from wiki_creator import studio_io
from wiki_creator.book_search import load_chapters, with_passages
from wiki_creator.lang import book_language, load_lang_config
from wiki_creator.person_facts import passage_keywords
from wiki_creator.registry import Registry

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_AGENT_YAML = PROJECT_ROOT / ".studio" / "agents" / "person-facts.agent.yaml"


def main() -> None:
    payload = studio_io.read_payload()
    ctx = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    paths = studio_io.paths_from_payload(payload)

    registry = Registry.load_from_processing(paths.processing)
    rows = person_rows(registry) if registry else []
    skip = None
    if registry is None:
        skip = f"registry.json not found in {paths.processing}"
    elif not rows:
        skip = "no PERSON entity with context"
    elif not load_chapters(paths.processing):
        skip = f"chapters.json not found in {paths.processing}"
    if skip:
        print(f"[person-facts] {skip} — no character renders its facts", file=sys.stderr)
        (paths.processing / ARTIFACT).unlink(missing_ok=True)
        studio_io.write_output(
            {"book_title": "", "entities": [], "prompt_fingerprint": "", "needs_verdict": False}
        )
        return

    lang_cfg = load_lang_config(book_language(ctx), allow_en_fallback=True)
    studio_io.write_output(
        {
            "book_title": str(ctx.get("title") or paths.processing.name),
            "entities": with_passages(rows, paths.processing, passage_keywords(lang_cfg)),
            "prompt_fingerprint": studio_io.prompt_fingerprint(
                [_AGENT_YAML, paths.processing / "chapters.json"], {}
            ),
            "needs_verdict": True,
        }
    )


if __name__ == "__main__":
    main()
