#!/usr/bin/env python3
"""Pre-step of the org-facts split (STU-2192): build the fan-out items.

Script executor interface: reads JSON from stdin, writes JSON to stdout.

The place-facts shape (see `place_facts_pre.py`), over the ORG roster:
one item per organization, carrying its identity and the passages
`book_search.select_passages` picked for it.

Input:  { "additional_context": "<book yaml>" }
Output: { "book_title", "entities", "prompt_fingerprint", "needs_verdict" }
"""

import sys
from pathlib import Path

import yaml

from scripts.org_facts import ARTIFACT, org_rows
from wiki_creator import studio_io
from wiki_creator.book_search import load_chapters, with_passages
from wiki_creator.lang import book_language, load_lang_config
from wiki_creator.org_facts import cue_words
from wiki_creator.registry import Registry

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_AGENT_YAML = PROJECT_ROOT / ".studio" / "agents" / "org-facts.agent.yaml"


def main() -> None:
    payload = studio_io.read_payload()
    ctx = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    paths = studio_io.paths_from_payload(payload)

    registry = Registry.load_from_processing(paths.processing)
    rows = org_rows(registry) if registry else []
    skip = None
    if registry is None:
        skip = f"registry.json not found in {paths.processing}"
    elif not rows:
        skip = "no ORG entity with context"
    elif not load_chapters(paths.processing):
        skip = f"chapters.json not found in {paths.processing}"
    if skip:
        print(f"[org-facts] {skip} — no organization renders its facts", file=sys.stderr)
        (paths.processing / ARTIFACT).unlink(missing_ok=True)
        studio_io.write_output(
            {"book_title": "", "entities": [], "prompt_fingerprint": "", "needs_verdict": False}
        )
        return

    cues = cue_words(load_lang_config(book_language(ctx), allow_en_fallback=True))
    markers = [word for words in cues.values() for word in words]
    studio_io.write_output(
        {
            "book_title": str(ctx.get("title") or paths.processing.name),
            "entities": with_passages(rows, paths.processing, markers),
            "prompt_fingerprint": studio_io.prompt_fingerprint(
                [_AGENT_YAML, paths.processing / "chapters.json"], {}
            ),
            "needs_verdict": True,
        }
    )


if __name__ == "__main__":
    main()
