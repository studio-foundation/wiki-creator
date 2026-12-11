#!/usr/bin/env python3
"""place-facts — what kind of place is it, where, ruled by whom, home to whom? (STU-784)

Script executor interface: reads JSON from stdin, writes JSON to stdout.

Post-step of the place-facts split. The `call: place-facts-verdict` stage before it
fans out one single-shot call per PLACE entity; this stage verifies each reply
against the book's own text and writes `place_facts.json`, which
`wiki_preparation.py` stamps onto the batch entity for the infobox.

Never fails a run: a place whose verdict cannot be obtained renders no slot.

Input:  { "additional_context": "<book yaml>",
          "all_stage_outputs": {"place-facts-verdict": {<map output>}} }
Output: { "decided", "roster" }
"""
import json
import sys

import yaml

from scripts.entity_status import contexts_by_entity, verdict_from_payload
from wiki_creator import studio_io
from wiki_creator.book_search import quote_surface
from wiki_creator.entity_affiliation import entity_rows
from wiki_creator.entity_status import build_name_index
from wiki_creator.lang import book_language, load_lang_config
from wiki_creator.place_facts import ARTIFACT_VERSION, parse_place_verdict
from wiki_creator.registry import Registry
from wiki_creator.roster import quote_names_value

VERDICT_STAGE = "place-facts-verdict"
ARTIFACT = "place_facts.json"


def place_rows(registry: Registry) -> list[dict]:
    """The fan-out's items. The pre and post stages both derive them from here: the
    map's results come back by index alone."""
    contexts = contexts_by_entity(registry, "PLACE")
    return entity_rows(
        [
            {"canonical_name": r.canonical_name, "aliases": r.aliases}
            for r in registry.entities
            if r.entity_type == "PLACE" and r.canonical_name in contexts
        ]
    )


def resolve_verdicts(
    rows: list[dict],
    map_output: object | None,
    book_text: str,
    roster: dict[str, dict[str, str]],
    lang: dict,
) -> dict[str, dict]:
    """Verified facts per place. Never raises: a missing map output, a failed item
    and an ungrounded reply all leave that place out."""
    results = map_output.get("results") if isinstance(map_output, dict) else None
    by_index = {
        r["index"]: r for r in results or [] if isinstance(r, dict) and isinstance(r.get("index"), int)
    }
    if not by_index:
        print(
            f"[place-facts] WARNING: no verdict (call skipped or failed) — none of the "
            f"{len(rows)} places render their facts",
            file=sys.stderr,
        )
    verdicts: dict[str, dict] = {}
    for i, row in enumerate(rows):
        result = by_index.get(i) or {}
        if result.get("status") != "success":
            continue
        facts = parse_place_verdict(
            result.get("output"), row["name"], row["aliases"], book_text, roster,
            lang.get("ruler_words", []), lang.get("reflexive_pronouns", []),
        )
        if facts:
            verdicts[row["name"]] = facts
    return _without_false_countries(verdicts, lang.get("country_words", []))


def _without_false_countries(verdicts: dict[str, dict], country_words: list[str]) -> dict[str, dict]:
    """Drop a ``country`` this book calls something else: a city is not a country,
    however truly the place lies in it (STU-2240)."""
    if not country_words:
        return verdicts
    kept: dict[str, dict] = {}
    for place, facts in verdicts.items():
        kind = verdicts.get(facts.get("country", {}).get("value"), {}).get("type")
        if kind and not any(quote_names_value(kind["value"], w) for w in country_words):
            facts = {k: v for k, v in facts.items() if k != "country"}
        if facts:
            kept[place] = facts
    return kept


def main() -> None:
    payload = studio_io.read_payload()
    paths = studio_io.paths_from_payload(payload)

    registry = Registry.load_from_processing(paths.processing)
    rows = place_rows(registry) if registry else []
    if registry is None or not rows:
        studio_io.write_output({"decided": 0, "roster": 0})
        return

    roster = build_name_index(
        [
            {"canonical_name": r.canonical_name, "aliases": r.aliases, "entity_type": r.entity_type}
            for r in registry.entities
        ]
    )
    ctx = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    lang = load_lang_config(book_language(ctx), allow_en_fallback=True)
    verdicts = resolve_verdicts(
        rows,
        verdict_from_payload(payload, VERDICT_STAGE),
        quote_surface(paths.processing),
        roster,
        lang,
    )
    (paths.processing / ARTIFACT).write_text(
        json.dumps({"version": ARTIFACT_VERSION, "verdicts": verdicts}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[place-facts] {len(verdicts)}/{len(rows)} places have facts", file=sys.stderr)
    studio_io.write_output({"decided": len(verdicts), "roster": len(rows)})


if __name__ == "__main__":
    main()
