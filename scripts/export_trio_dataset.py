#!/usr/bin/env python3
"""Export the entity-trio verdicts as a LoRA dataset, held out by book (STU-547).

Writes ``<out>/{train,eval}.jsonl`` and ``<out>/stats.json``. Deterministic, no
LLM call: inputs are rebuilt from today's code, targets are stored verdicts that
pass the gate against those inputs. Pure logic in ``wiki_creator/trio_dataset.py``.

    python scripts/export_trio_dataset.py [--eval-book SLUG]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from wiki_creator.library import discover_books
from wiki_creator.paths import book_paths_from_yaml
from wiki_creator.trio_dataset import PROJECT_ROOT, book_examples, load_run_verdicts, split_by_book


def export(root: Path, runs_dir: Path, out: Path, eval_book: str | None) -> dict:
    run_verdicts = load_run_verdicts(runs_dir, root)
    examples: list[dict] = []
    books: dict[str, dict] = {}
    for book in discover_books(root):
        processing = root / book_paths_from_yaml(root / book.yaml_path).processing
        found, counts = book_examples(root / book.yaml_path, processing, run_verdicts)
        if counts:
            examples.extend(found)
            books[book.slug] = counts

    if eval_book is None:
        kept = Counter(e["book"] for e in examples if e["label"] == "kept")
        eval_book = kept.most_common(1)[0][0] if kept else None
    train, held, dropped_shared = split_by_book(examples, eval_book or "")

    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train", train), ("eval", held)):
        with (out / f"{name}.jsonl").open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    stats = {
        "eval_book": eval_book,
        "train": len(train),
        "eval": len(held),
        "dropped_shared_entity": dropped_shared,
        "books": books,
    }
    (out / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--eval-book", help="book slug held out whole (default: the one with the most kept verdicts)")
    parser.add_argument("--runs-dir", type=Path, default=PROJECT_ROOT / ".studio" / "runs")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "processing_output" / "lora" / "trio")
    args = parser.parse_args()
    stats = export(PROJECT_ROOT, args.runs_dir, args.out, args.eval_book)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
