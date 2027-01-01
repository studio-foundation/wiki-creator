"""Entity-trio verdicts as a LoRA dataset, held out by book (STU-547).

Each example is one single-shot verdict call as the pipeline makes it today:
the system message Studio serves the slot agent (`system_prompt`), and the
item input rebuilt from the current code (`book_search.select_passages` over
`chapters.json`), never an old prompt, rendered as the user message Studio
builds from it (`user_turn`).
The target is a stored verdict, kept only when it passes the slot's production
gate against the *rebuilt passages*, not the whole book: a model trained on it
must be able to find the quote in what it is shown.

Verdicts come from two sources. A book's `entity_<slot>.json` stores only
non-`unknown` verdicts, so a roster entity it does not name becomes an
`unknown` example. A Studio run log (`.studio/runs/*.jsonl`) carries the map
fan-out's raw per-item results, explicit abstentions and the model included;
a run newer than the artifact wins.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import yaml

from wiki_creator import entity_affiliation, entity_species, entity_status, studio_io
from wiki_creator.book_search import chapter_variants, select_passages
from wiki_creator.canonicalize import canonical_key
from wiki_creator.lang import book_language, load_lang_config
from wiki_creator.ner import ner_config
from wiki_creator.paths import book_paths_from_epub
from wiki_creator.registry import Registry
from wiki_creator.roster import is_quoted

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STUDIO_DIR = PROJECT_ROOT / ".studio"
AGENTS_DIR = STUDIO_DIR / "agents"


@dataclass(frozen=True)
class Slot:
    name: str
    unknown: str
    parse: Callable[..., dict | None]

    @property
    def abstention(self) -> dict:
        return {self.name: self.unknown}


SLOTS = (
    Slot("status", "unknown", entity_status.parse_status_verdict),
    Slot("affiliation", "", entity_affiliation.parse_affiliation_verdict),
    Slot("species", "", entity_species.parse_species_verdict),
)


def system_prompt(slot: Slot) -> str:
    """The system message Studio serves the slot agent (STU-2383).

    The agent's ``system_prompt``, then ``invariants.md``, then the output-format
    block Studio derives from the item contract's ``required_fields``. Pinned
    against a recorded Studio request by ``tests/fixtures/trio_user_turn``.
    """
    agent = yaml.safe_load(agent_path(slot).read_text(encoding="utf-8"))
    contract = yaml.safe_load(
        (STUDIO_DIR / "contracts" / f"entity-{slot.name}-item.contract.yaml").read_text(encoding="utf-8")
    )
    fields = contract["schema"]["required_fields"]
    invariants = (STUDIO_DIR / "invariants.md").read_text(encoding="utf-8")
    return (
        f"{agent['system_prompt']}\n\n---\n\n## Project Invariants\n\n{invariants}\n\n"
        "## REQUIRED OUTPUT FORMAT\n\n"
        "You MUST respond with a valid JSON object. Your entire response must be parseable JSON"
        " — no markdown, no code blocks, no explanatory text before or after.\n\n"
        "The JSON object MUST contain these fields:\n"
        + "".join(f'- "{f}" — string\n' for f in fields)
        + "\nExample structure:\n{\n"
        + ",\n".join(f'  "{f}": "..."' for f in fields)
        + "\n}\n\n"
        "CRITICAL: If your response is not valid JSON with ALL required fields, it will be rejected"
        " and you will be asked to retry.\n"
        "Pay attention to field types: arrays must be arrays, objects must be objects."
        " Do NOT flatten structured fields into plain strings."
    )


def agent_path(slot: Slot) -> Path:
    return AGENTS_DIR / f"entity-{slot.name}.agent.yaml"


def user_turn(item: dict) -> str:
    """The user message Studio sends the slot agent for one fan-out item (STU-2368).

    The item pipelines set ``context.include: []``, so the message is Studio's
    ``## Task`` section alone: one ``### <field>`` per input field, in the map's
    input order, a non-string value as compact ``JSON.stringify``. Pinned
    against a recorded Studio request by ``tests/fixtures/trio_user_turn``.
    """
    def text(value: object) -> str:
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    return "## Task\n\n" + "\n\n".join(f"### {name}\n\n{text(value)}" for name, value in item.items())


def roster(registry: Registry) -> list[dict]:
    """The PERSON entities the slot's pre stage fans out over."""
    return entity_status.entity_rows(
        [
            {"canonical_name": record.canonical_name, "aliases": record.aliases}
            for record in registry.entities
            if record.entity_type == "PERSON"
            and any(mention.context and mention.context.strip() for mention in record.mentions)
        ]
    )


def _name_index(registry: Registry) -> dict[str, dict[str, str]]:
    return entity_status.build_name_index(
        [
            {"entity_type": r.entity_type, "canonical_name": r.canonical_name, "aliases": r.aliases}
            for r in registry.entities
        ]
    )


def gate(slot: Slot, output: object, row: dict, passages: list[dict], name_index: dict) -> dict | None:
    """The verdict as production would keep it, grounded in ``passages`` alone."""
    text = "\n\n".join(p["text"] for p in passages)
    if slot.name == "status":
        verdict = slot.parse(output, row["name"], row["aliases"], text, name_index)
    else:
        verdict = slot.parse(output, row["name"], row["aliases"], text)
    if verdict is None or not is_quoted(verdict["quote"], passages):
        return None
    return verdict


def is_abstention(slot: Slot, output: object) -> bool:
    if isinstance(output, str):
        try:
            output = json.loads(output)
        except ValueError:
            return False
    if not isinstance(output, dict):
        return False
    return str(output.get(slot.name) or "").strip().lower() == slot.unknown


def load_run_verdicts(runs_dir: Path, root: Path = PROJECT_ROOT) -> dict[tuple[str, str], dict]:
    """Per (resolved processing dir, slot): the latest run's ``{"ts", "models", "outputs"}``.

    ``outputs`` maps an entity name to its raw map result; an item whose child
    run failed is absent — it was asked, but never answered.
    """
    found: dict[tuple[str, str], dict] = {}
    for log in sorted(Path(runs_dir).glob("*.jsonl")):
        processing = None
        items: dict[str, list[dict]] = {}
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            file_path = (event.get("input") or {}).get("file_path") if event.get("event") == "pipeline_start" else None
            if processing is None and isinstance(file_path, str) and file_path:
                processing = str((root / book_paths_from_epub(root / file_path).processing).resolve())
            if event.get("event") != "stage_complete" or event.get("status") != "success":
                continue
            stage = str(event.get("stage") or "")
            for slot in SLOTS:
                output = event.get("output") or {}
                if stage == f"entity-{slot.name}-pre":
                    items[slot.name] = output.get("entities") or []
                elif stage == f"entity-{slot.name}-verdict" and processing and slot.name in items:
                    found[(processing, slot.name)] = _pair(items.pop(slot.name), output, event.get("ts", ""))
                elif stage == f"entity-{slot.name}" and processing and (processing, slot.name) in found:
                    # The post stage writes the artifact: a run is as new as that write.
                    found[(processing, slot.name)]["ts"] = event.get("ts", "")
    return found


def _pair(entities: list[dict], map_output: dict, ts: str) -> dict:
    outputs: dict[str, object] = {}
    models: set[str] = set()
    for result in map_output.get("results") or []:
        index = result.get("index")
        if result.get("status") != "success" or not isinstance(index, int) or index >= len(entities):
            continue
        outputs[entities[index]["name"]] = result.get("output")
        models.update((result.get("token_usage") or {}).get("by_model") or {})
    return {"ts": ts, "models": sorted(models), "outputs": outputs}


def _artifact(processing: Path, slot: Slot) -> tuple[float, dict] | None:
    path = processing / f"entity_{slot.name}.json"
    try:
        verdicts = json.loads(path.read_text(encoding="utf-8")).get("verdicts") or {}
    except (OSError, ValueError):
        return None
    return path.stat().st_mtime, verdicts


def _epoch(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def book_examples(
    book_yaml: Path, processing: Path, run_verdicts: dict[tuple[str, str], dict]
) -> tuple[list[dict], dict]:
    """Every trio example one book yields, and its per-slot counts."""
    ctx = yaml.safe_load(book_yaml.read_text(encoding="utf-8")) or {}
    registry = Registry.load_from_processing(processing)
    original, _ = chapter_variants(processing)
    stats: dict[str, dict] = {}
    if registry is None or not original:
        return [], stats

    rows = roster(registry)
    name_index = _name_index(registry)
    lang = load_lang_config(book_language(ctx), allow_en_fallback=True)
    book_title = str(ctx.get("title") or processing.name)
    examples: list[dict] = []
    for slot in SLOTS:
        if slot.name == "species" and not ner_config(ctx).invented_names:
            continue
        run = run_verdicts.get((str(processing.resolve()), slot.name))
        artifact = _artifact(processing, slot)
        if run is None and artifact is None:
            continue
        if artifact is None or (run is not None and _epoch(run["ts"]) >= artifact[0]):
            assert run is not None
            source, models, outputs, implicit_unknown = "run", run["models"], run["outputs"], False
        else:
            source, models, outputs, implicit_unknown = "artifact", [], artifact[1], True

        counts = {"source": source, "models": models, "kept": 0, "dropped_by_gate": 0, "unknown": 0}
        prompt = system_prompt(slot)
        fingerprint = studio_io.prompt_fingerprint([agent_path(slot), processing / "chapters.json"], {})
        markers = lang.get(f"{slot.name}_markers", [])
        for row in rows:
            if row["name"] in outputs:
                output = outputs[row["name"]]
            elif implicit_unknown:
                output = slot.abstention
            else:
                continue
            passages = select_passages(original, {}, row["name"], row["aliases"], markers)
            if is_abstention(slot, output):
                target, label = slot.abstention, "unknown"
            else:
                verdict = gate(slot, output, row, passages, name_index)
                if verdict is None:
                    counts["dropped_by_gate"] += 1
                    continue
                target, label = verdict, "kept"
            counts[label] += 1
            examples.append(
                {
                    "messages": [
                        {"role": "system", "content": prompt},
                        {
                            "role": "user",
                            "content": user_turn(
                                {
                                    "book_title": book_title,
                                    "name": row["name"],
                                    "aliases": row["aliases"],
                                    "passages": passages,
                                    "prompt_fingerprint": fingerprint,
                                }
                            ),
                        },
                        {"role": "assistant", "content": json.dumps(target, ensure_ascii=False)},
                    ],
                    "book": processing.name,
                    "slot": slot.name,
                    "entity": row["name"],
                    "label": label,
                }
            )
        stats[slot.name] = counts
    return examples, stats


def split_by_book(examples: list[dict], eval_book: str) -> tuple[list[dict], list[dict], int]:
    """``eval_book`` whole on the eval side; a train example naming one of its
    entities is dropped, so no entity sits on both sides (tomes of one series
    share a cast). Returns ``(train, eval, dropped_shared)``."""
    held = [e for e in examples if e["book"] == eval_book]
    held_keys = {canonical_key(e["entity"]) for e in held}
    rest = [e for e in examples if e["book"] != eval_book]
    train = [e for e in rest if canonical_key(e["entity"]) not in held_keys]
    return train, held, len(rest) - len(train)
