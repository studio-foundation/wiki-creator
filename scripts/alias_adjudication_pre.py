#!/usr/bin/env python3
"""Pre-step of the alias-adjudication split (STU-589): build the roster input.

Script executor interface: reads JSON from stdin, writes JSON to stdout.

Emits the rendered PERSON roster and whether a verdict is still needed — the
`call: alias-adjudication-verdict` stage that follows runs the LLM only when
`needs_verdict` is true (cache miss, roster of at least two). The verdict cache
stays keyed on the roster rows themselves (STU-539), so this stage deciding
"no call needed" is exactly the old in-script cache hit.

Input:  { "all_stage_outputs": {"alias-resolution": {...}} }
Output: { "book_title", "roster", "needs_verdict" }
"""

import json
import sys

import yaml

from scripts.alias_adjudication import (
    judged_persons,
    judged_rows,
    language_config,
    load_mentions,
    type_bare_titles,
)
from wiki_creator import studio_io
from wiki_creator.alias_adjudication import load_cached_merges, render_roster
from wiki_creator.book_search import chapter_variants


def main() -> None:
    payload = studio_io.read_payload()
    all_stage_outputs = payload.get("all_stage_outputs", {})
    previous_outputs = payload.get("previous_outputs", {})
    source = (
        all_stage_outputs.get("alias-resolution")
        or previous_outputs.get("alias-resolution")
        or payload.get("previous_stage_output")
        or {}
    )
    ctx = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    paths = studio_io.paths_from_payload(payload)
    lang_cfg = language_config(ctx)
    mentions = load_mentions(paths.processing)
    entities = type_bare_titles(source.get("entities", []), lang_cfg)
    persons = judged_persons(entities, mentions, paths.processing, lang_cfg)

    if len(persons) < 2:
        json.dump(
            {"book_title": "", "roster": "", "needs_verdict": False},
            sys.stdout,
            ensure_ascii=False,
        )
        return

    rows = judged_rows(persons, mentions, lang_cfg, chapter_variants(paths.processing)[0])
    cached = load_cached_merges(paths.processing / "alias_adjudication.json", rows)

    json.dump(
        {
            "book_title": str(ctx.get("title") or paths.processing.name),
            "roster": render_roster(rows),
            "needs_verdict": cached is None,
        },
        sys.stdout,
        ensure_ascii=False,
    )


if __name__ == "__main__":
    main()
