#!/usr/bin/env python3
"""person-facts — gender, age, occupation, residence, hair, eyes (STU-783)

Script executor interface: reads JSON from stdin, writes JSON to stdout.

Post-step of the person-facts split. The `call: person-facts-verdict` stage before it
fans out one single-shot call per PERSON entity; this stage verifies each reply
against the book's own text and writes `person_facts.json`, which
`wiki_preparation.py` stamps onto the batch entity for the infobox.

Never fails a run: a character whose verdict cannot be obtained renders no slot.

Input:  { "additional_context": "<book yaml>",
          "all_stage_outputs": {"person-facts-verdict": {<map output>}} }
Output: { "decided", "roster" }
"""
import json
import sys

import yaml

from scripts.entity_status import contexts_by_entity, verdict_from_payload
from scripts.wiki_preparation import load_species_verdicts
from wiki_creator import studio_io
from wiki_creator.book_search import quote_surface
from wiki_creator.entity_status import build_name_index, entity_rows
from wiki_creator.lang import book_language, load_lang_config
from wiki_creator.person_facts import ARTIFACT_VERSION, parse_person_verdict
from wiki_creator.registry import Registry

VERDICT_STAGE = "person-facts-verdict"
ARTIFACT = "person_facts.json"


def person_rows(registry: Registry) -> list[dict]:
    """The fan-out's items. The pre and post stages both derive them from here: the
    map's results come back by index alone."""
    contexts = contexts_by_entity(registry)
    return entity_rows(
        [
            {"canonical_name": r.canonical_name, "aliases": r.aliases}
            for r in registry.entities
            if r.entity_type == "PERSON" and r.canonical_name in contexts
        ]
    )


def resolve_verdicts(
    rows: list[dict],
    map_output: object | None,
    book_text: str,
    places: dict[str, str],
    lang_cfg: dict,
    species: dict[str, dict] | None = None,
) -> dict[str, dict]:
    """Verified facts per character. Never raises: a missing map output, a failed
    item and an ungrounded reply all leave that character out. ``species`` is
    entity-species' verdicts, so an occupation naming the character's kind drops."""
    results = map_output.get("results") if isinstance(map_output, dict) else None
    by_index = {
        r["index"]: r for r in results or [] if isinstance(r, dict) and isinstance(r.get("index"), int)
    }
    if not by_index:
        print(
            f"[person-facts] WARNING: no verdict (call skipped or failed) — none of the "
            f"{len(rows)} characters render their facts",
            file=sys.stderr,
        )
    verdicts: dict[str, dict] = {}
    for i, row in enumerate(rows):
        result = by_index.get(i) or {}
        if result.get("status") != "success":
            continue
        facts = parse_person_verdict(
            result.get("output"), row["name"], row["aliases"], book_text, places, lang_cfg,
            str(((species or {}).get(row["name"]) or {}).get("species") or ""),
        )
        if facts:
            verdicts[row["name"]] = facts
    return verdicts


def main() -> None:
    payload = studio_io.read_payload()
    ctx = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    paths = studio_io.paths_from_payload(payload)

    registry = Registry.load_from_processing(paths.processing)
    rows = person_rows(registry) if registry else []
    if registry is None or not rows:
        studio_io.write_output({"decided": 0, "roster": 0})
        return

    places = build_name_index(
        [
            {"canonical_name": r.canonical_name, "aliases": r.aliases, "entity_type": r.entity_type}
            for r in registry.entities
        ]
    )["PLACE"]
    verdicts = resolve_verdicts(
        rows,
        verdict_from_payload(payload, VERDICT_STAGE),
        quote_surface(paths.processing),
        places,
        load_lang_config(book_language(ctx), allow_en_fallback=True),
        load_species_verdicts(paths.processing),
    )
    (paths.processing / ARTIFACT).write_text(
        json.dumps({"version": ARTIFACT_VERSION, "verdicts": verdicts}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[person-facts] {len(verdicts)}/{len(rows)} characters have facts", file=sys.stderr)
    studio_io.write_output({"decided": len(verdicts), "roster": len(rows)})


if __name__ == "__main__":
    main()
