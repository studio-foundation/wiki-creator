#!/usr/bin/env python3
"""Standalone relationship classifier: one `studio run classify-relationships` per book.

Usage:
    python scripts/classify_relationships.py --book library/.../book.yaml
    python scripts/classify_relationships.py --book library/.../book.yaml --dry-run

Input:  processing_output/<slug>/relationships.json
Output: processing_output/<slug>/relationships_classified.json

The engine fans out one child run per batch of at most `_BATCH_SIZE` pairs,
packed under a token budget (`map` stage, STU-589/751/2021) with `resume: true` (STU-605): a completed batch replays
free on a re-run, a failed batch is never cached and retries whole (resume
granularity coarsened from pair to batch in STU-751 — a failed batch re-pays
every pair in it), and the resume key carries the classifier prompt
fingerprint so a prompt or vocabulary edit re-classifies every pair (STU-560).
RALPH retries and the classification-validation group live in the child
pipeline — the subprocess-level retry layer this script used to need
(`_CLASSIFIER_MAX_ATTEMPTS`) is gone from the production path.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml


from wiki_creator import studio_io
from wiki_creator.book_search import CONTEXT_WINDOW_TOKENS, estimate_tokens
from wiki_creator.page_templates import confidence_definitions, relationship_definitions
from wiki_creator.paths import book_paths_from_yaml
from wiki_creator.registry import Registry
from wiki_creator.relationship_fold import fold_relationships
from wiki_creator.types import Relationship, RelationshipBundle
from scripts.relationship_extraction import (
    classifier_item_input,
    _should_classify_pair,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_AGENTS_DIR = PROJECT_ROOT / ".studio" / "agents"


def _classifier_fingerprint(*, book_config: dict, novel_summary: str, pre_typed: bool) -> str:
    """Fingerprint the config every verdict in the artifact was produced under.

    The resume state is the output artifact itself, keyed per pair — so before
    STU-589 an edited classifier prompt or a changed type/confidence vocabulary
    replayed the stale verdicts silently. This busts the whole resume when any of
    them moves (the pair evidence is the per-item input and already re-keys itself).
    """
    return studio_io.prompt_fingerprint(
        agents=[
            _AGENTS_DIR / "relationship-classifier.agent.yaml",
            _AGENTS_DIR / "relationship-classifier-validator.agent.yaml",
        ],
        config={
            "relationship_types": relationship_definitions(book_config=book_config),
            "confidence_levels": confidence_definitions(),
            "novel_summary": novel_summary,
            "pre_typed": pre_typed,
        },
    )


# Fields the LLM classifier is allowed to contribute to a relationship dict
# (relationship-classifier-item.contract.yaml required_fields ∩ Relationship).
# Everything else the freeform LLM JSON might carry (reasoning, notes,
# evidence_kind, …) is dropped so {**pair, **classification} can only produce a
# valid Relationship.
_KNOWN_CLASSIFICATION_KEYS = frozenset(
    {"relationship_type", "direction", "evolution", "key_moments", "evidence", "confidence"}
)

# STU-556: a pair discovered by the schema pass is already typed and directed
# (20/20 against a human gold on Eragon), so the demoted classifier contributes
# only prose — it must not overwrite the type it was handed. A co-occurrence-
# fallback pair carries no type, so the classifier still types it (and grades
# its own confidence) via the full key set above. `confidence` is deliberately
# absent here (STU-751): a discovered pair's grade is already on the folded
# pair itself, derived from the discovery vote pattern
# (`relationship_discovery.aggregate`) rather than asked of the classifier —
# the agent is told not to re-grade it, and even a stray value would be
# dropped here rather than overwrite the deterministic one.
_PROSE_KEYS = frozenset({"evolution", "key_moments"})

# STU-751: pairs grouped into one classify-relationships map item. Per-call
# fixed overhead (system prompt, type/confidence vocabulary, role-context
# boilerplate) dominates a single-pair call's input — the same shape STU-603
# measured on discovery — so batching amortizes it across several pairs.
_BATCH_SIZE = 6

# STU-2021: a pair carries its sample contexts, so a batch's size depends on the
# pairs, not their count; six Alice pairs filled a 32k local window. The whole
# request, system prompt included (STU-2250), gets half the window; the other
# half holds the reply and the chars/4 estimate's error. Studio cannot report a
# provider's window, so a large-window provider declares it in .env to keep full
# batches.
_TRIMMABLE_KEYS = ("sample_contexts", "role_contexts_a", "role_contexts_b")


def _system_prompt_tokens() -> int:
    """The classifier's system prompt: its agent's, plus the invariants Studio appends."""
    agent = yaml.safe_load((_AGENTS_DIR / "relationship-classifier.agent.yaml").read_text(encoding="utf-8"))
    invariants = (PROJECT_ROOT / ".studio" / "invariants.md").read_text(encoding="utf-8")
    return estimate_tokens(agent["system_prompt"] + invariants)


def _batch_token_budget() -> int:
    window = int(os.environ.get("STUDIO_BULK_CONTEXT_TOKENS") or CONTEXT_WINDOW_TOKENS)
    return window // 2 - _system_prompt_tokens()


def _item_tokens(item: dict) -> int:
    return estimate_tokens(json.dumps(item, ensure_ascii=False))


def _trim_to_budget(item: dict, budget: int) -> dict:
    """Drop the last context of the longest list until the pair fits; never drop the pair."""
    item = {**item, **{k: list(item.get(k) or []) for k in _TRIMMABLE_KEYS}}
    while _item_tokens(item) > budget:
        longest = max(_TRIMMABLE_KEYS, key=lambda k: len(item[k]))
        if not item[longest]:
            break
        item[longest].pop()
    return item


def _batched(items: list[dict], budget: int, max_pairs: int = _BATCH_SIZE) -> list[list[dict]]:
    batches: list[list[dict]] = []
    batch: list[dict] = []
    used = 0
    for item in items:
        item = _trim_to_budget(item, budget)
        tokens = _item_tokens(item)
        if batch and (len(batch) == max_pairs or used + tokens > budget):
            batches.append(batch)
            batch, used = [], 0
        batch.append(item)
        used += tokens
    if batch:
        batches.append(batch)
    return batches


def _select_input(processing: Path) -> tuple[Path, bool]:
    """Choose the relation graph to classify: the schema-discovered typed graph if
    present (STU-556), else the deterministic co-occurrence graph. Returns
    ``(path, pre_typed)`` — ``pre_typed`` is True when the pairs already carry a
    type the classifier must preserve rather than decide."""
    discovered = processing / "relationships_discovered.json"
    if discovered.exists():
        return discovered, True
    return processing / "relationships.json", False


def _merge_classification(pair: dict, classification: dict, *, pre_typed: bool) -> dict:
    """Fold the classifier's contribution onto a pair. For a discovered pair only
    prose is taken (the discovered type/direction/evidence/confidence stand);
    for a co-occurrence pair the classifier's type/direction/confidence too."""
    keys = _PROSE_KEYS if pre_typed else _KNOWN_CLASSIFICATION_KEYS
    contrib = {k: v for k, v in classification.items() if k in keys and v is not None}
    return {**pair, **contrib}

# STU-496: how many per-entity role/status excerpts to surface to the classifier.
_MAX_ROLE_CONTEXTS = 6


def _entity_role_contexts(
    registry: Registry, max_per_entity: int = _MAX_ROLE_CONTEXTS
) -> dict[str, list[str]]:
    """Per-entity context sentences that establish role/status/faction (STU-496).

    Structural pairs (rival Champions, institutional employer, mediated killer)
    never share a dyadic scene, so the classifier needs each entity's own
    role-establishing excerpts. The first mention usually introduces the
    character with their title/role, so the earliest context is always kept;
    the rest are sampled evenly across the entity's mentions.
    """
    out: dict[str, list[str]] = {}
    for rec in registry.entities:
        seen: set[str] = set()
        contexts: list[str] = []
        for mention in rec.mentions:
            sentence = (mention.context or "").strip()
            if sentence and sentence not in seen:
                seen.add(sentence)
                contexts.append(sentence)
        if len(contexts) <= max_per_entity:
            out[rec.canonical_name] = contexts
        else:
            step = len(contexts) / max_per_entity
            out[rec.canonical_name] = [contexts[int(i * step)] for i in range(max_per_entity)]
    return out


_TIMEOUT_SECONDS = 7200


def _run_classify_fanout(
    batches: list[list[dict]], prompt_fingerprint: str
) -> tuple[dict | None, str | None]:
    """One `studio run` fanning out over all classifiable pair batches (STU-751).

    Returns (map_output, error).
    """
    payload = {
        "batches": [{"pairs": batch} for batch in batches],
        "prompt_fingerprint": prompt_fingerprint,
    }
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".yaml", delete=False) as tmp:
        yaml.safe_dump(payload, tmp, sort_keys=False, allow_unicode=True)
        input_path = tmp.name
    cmd = ["studio", "run", "classify-relationships", "--input-file", input_path, "--json"]
    try:
        result = subprocess.run(
            cmd, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=_TIMEOUT_SECONDS
        )
    except FileNotFoundError:
        return None, "studio_cli_missing"
    except subprocess.TimeoutExpired:
        return None, "studio_run_timeout"
    finally:
        Path(input_path).unlink(missing_ok=True)
    if result.returncode != 0:
        return None, "studio_run_failed"
    map_output = studio_io.stage_output_from_stdout(result.stdout or "", "classify")
    if map_output is None:
        return None, "studio_run_output_missing"
    return map_output, None


def _save(output_path: Path, base: dict, classified: list[dict]) -> None:
    bundle = RelationshipBundle(
        entities=base.get("entities", []),
        relationships=[Relationship(**r) for r in classified],
        stats=base.get("stats", {}),
        narrator=base.get("narrator"),
    )
    studio_io.save_artifact(output_path, bundle, RelationshipBundle)


VERDICT_STAGE = "classify-relationships-verdict"


def _map_output_from_payload(payload: dict) -> dict | None:
    """The `classify-relationships` call's map output, from stage context (or None)."""
    verdict = payload.get("all_stage_outputs", {}).get(VERDICT_STAGE)
    if verdict is None:
        verdict = payload.get("previous_outputs", {}).get(VERDICT_STAGE)
    return verdict if isinstance(verdict, dict) else None


def prepare_classify(book_cfg: dict, book_paths) -> tuple[dict | None, str | None]:
    """Fold the graph and split it into classifiable pairs — shared by pre/post/`--book`.

    Returns `(prep, None)` with `items` (the fan-out input) and everything the
    post merge needs (`to_classify`/`passthrough`/`base`/`pre_typed`), or
    `(None, reason)` when the input artifact is missing.
    """
    input_path, pre_typed = _select_input(book_paths.processing)
    output_path = book_paths.processing / "relationships_classified.json"

    if not input_path.exists():
        print(f"[classify-relationships] input not found: {input_path}", file=sys.stderr)
        return None, "missing_input"

    print(
        f"[classify-relationships] Source: {input_path.name} "
        f"({'schema-discovered, typed' if pre_typed else 'co-occurrence, untyped'})",
        file=sys.stderr,
    )

    # dict-only boundary: the per-pair merge below stays dict-based — validated
    # on load here, converted back to plain dicts.
    bundle = studio_io.load_artifact(input_path, RelationshipBundle)
    data = studio_io.to_dict(bundle)
    relationships = data.get("relationships", [])
    entity_types = {e["canonical_name"]: e.get("type", "") for e in data.get("entities", [])}
    base = {k: v for k, v in data.items() if k != "relationships"}

    # STU-435: fold the co-occurrence graph onto canonical entities before
    # classifying, so each canonical pair is classified exactly once on the
    # summed signal instead of alias fragments.
    registry_path = book_paths.processing / "registry.json"
    role_contexts: dict[str, list[str]] = {}
    if registry_path.exists():
        registry = Registry.load(registry_path)
        before = len(relationships)
        relationships = fold_relationships(relationships, registry)
        entity_types = {rec.canonical_name: rec.entity_type for rec in registry.entities}
        role_contexts = _entity_role_contexts(registry)
        print(
            f"[classify-relationships] Folded {before} surface edges into "
            f"{len(relationships)} canonical pairs via registry.alias_table()",
            file=sys.stderr,
        )
    else:
        print(
            f"[classify-relationships] registry.json not found ({registry_path}) — "
            "classifying unfolded surface edges, no role contexts (STU-496)",
            file=sys.stderr,
        )

    novel_summary = book_cfg.get("novel_summary") or ""
    fingerprint = _classifier_fingerprint(
        book_config=book_cfg, novel_summary=novel_summary, pre_typed=pre_typed
    )
    base_stats = dict(base.get("stats") or {})
    base_stats["classifier_prompt"] = fingerprint
    base["stats"] = base_stats

    to_classify = [r for r in relationships if _should_classify_pair(r, entity_types)]
    passthrough = [r for r in relationships if not _should_classify_pair(r, entity_types)]
    print(
        f"[classify-relationships] {len(relationships)} pairs total | "
        f"{len(passthrough)} non-interpersonal (pass through) | "
        f"{len(to_classify)} to classify",
        file=sys.stderr,
    )

    items = [
        classifier_item_input(
            pair,
            novel_summary=novel_summary,
            role_contexts_a=role_contexts.get(pair.get("entity_a", ""), []),
            role_contexts_b=role_contexts.get(pair.get("entity_b", ""), []),
            book_config=book_cfg,
        )
        for pair in to_classify
    ]
    budget = _batch_token_budget()
    batches = _batched(items, budget)
    if batches:
        print(
            f"[classify-relationships] {len(items)} pairs → {len(batches)} batches "
            f"of up to {_BATCH_SIZE} pairs / ~{budget} tokens (STU-751/2021)",
            file=sys.stderr,
        )
    return {
        "output_path": output_path,
        "pre_typed": pre_typed,
        "base": base,
        "to_classify": to_classify,
        "passthrough": passthrough,
        "items": items,
        "batches": batches,
        "fingerprint": fingerprint,
        "total": len(relationships),
    }, None


def collect_and_save_classify(prep: dict, map_output: dict | None, error: str | None) -> dict:
    """Merge the map classifications onto the pairs and write the artifact."""
    to_classify = prep["to_classify"]
    pre_typed = prep["pre_typed"]
    classified: list[dict] = list(prep["passthrough"])

    if (error or map_output is None) and to_classify:
        # STU-562: an unjudged Studio failure is stamped, never conflated with a
        # decline — a re-run retries every stamped pair.
        reason = error or "no_verdict"
        print(
            f"[classify-relationships] WARNING: {reason} — stamping "
            f"{len(to_classify)} pairs classification_error",
            file=sys.stderr,
        )
        classified.extend({**pair, "classification_error": reason} for pair in to_classify)
    elif to_classify:
        results_by_index: dict[int, dict] = {}
        for result in map_output.get("results") or []:
            if isinstance(result, dict) and isinstance(result.get("index"), int):
                results_by_index[result["index"]] = result
        # STU-751: a map item is a batch of pairs — unbatch by position within it.
        # A batch-level failure (or a short/off-shape `classifications` list)
        # stamps every pair still in it, mirroring the STU-562 per-pair error
        # path one level up.
        positions = [(b, j) for b, batch in enumerate(prep["batches"]) for j in range(len(batch))]
        for pair, (batch_index, within_batch) in zip(to_classify, positions, strict=True):
            result = results_by_index.get(batch_index)
            label = f"{pair.get('entity_a', '?')}↔{pair.get('entity_b', '?')}"
            classification = None
            if result and result.get("status") == "success" and isinstance(result.get("output"), dict):
                classifications = result["output"].get("classifications")
                if isinstance(classifications, list) and within_batch < len(classifications):
                    candidate = classifications[within_batch]
                    classification = candidate if isinstance(candidate, dict) else None
            if classification is not None:
                merged = _merge_classification(pair, classification, pre_typed=pre_typed)
                print(f"  [CLF]  {label} → {merged.get('relationship_type') or 'null'}", file=sys.stderr)
            else:
                item_error = (result or {}).get("error") or "no_result"
                merged = {**pair, "classification_error": str(item_error)}
                print(f"  [WARN] {label}: {item_error} — will retry next run", file=sys.stderr)
            classified.append(merged)
        resumed = map_output.get("resumed", 0)
        if resumed:
            print(f"[classify-relationships] {resumed} batches served from resume cache", file=sys.stderr)

    _save(prep["output_path"], prep["base"], classified)
    succeeded = sum(1 for r in classified if r.get("relationship_type") is not None)
    errored = sum(1 for r in classified if r.get("classification_error"))
    summary = f"\n[classify-relationships] Done — {len(classified)} total, {succeeded} classified"
    if errored:
        summary += f", {errored} unjudged (Studio error)"
    print(summary, file=sys.stderr)
    return {"pairs": len(classified), "classified": succeeded, "unjudged": errored}


def run(book_cfg: dict, book_paths, *, dry_run: bool = False) -> dict:
    """Standalone (`--book`) path: shells one nested `studio run` itself."""
    prep, skip = prepare_classify(book_cfg, book_paths)
    if skip:
        sys.exit(1)
    if dry_run or not prep["to_classify"]:
        return collect_and_save_classify(prep, None, None)
    map_output, error = _run_classify_fanout(prep["batches"], prep["fingerprint"])
    return collect_and_save_classify(prep, map_output, error)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Classify relationships via Studio (relationship-classifier-item pipeline)."
    )
    parser.add_argument(
        "--book",
        help="Path to book YAML, e.g. library/sarah_j_maas/throne-of-glass/books/01-throne-of-glass.yaml "
             "(standalone mode)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Skip Studio calls, pass pairs through unchanged",
    )
    args, _ = parser.parse_known_args()

    if args.book:
        with open(args.book, encoding="utf-8") as f:
            book_cfg = yaml.safe_load(f) or {}
        run(book_cfg, book_paths_from_yaml(args.book), dry_run=args.dry_run)
        return

    # Studio post stage (STU-621): the `call: classify-relationships-verdict`
    # stage already ran the map; merge its output. book yaml in additional_context,
    # artifacts from disk.
    payload = studio_io.read_payload()
    book_cfg = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    prep, skip = prepare_classify(book_cfg, studio_io.paths_from_payload(payload))
    if skip:
        studio_io.write_output({"skipped": skip})
        return
    summary = collect_and_save_classify(prep, _map_output_from_payload(payload), None)
    studio_io.write_output(summary)


if __name__ == "__main__":
    main()
