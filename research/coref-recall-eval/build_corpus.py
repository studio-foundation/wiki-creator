"""Write Alice's `chapters.json` and `chapters_resolved.json` the way the pipeline does.

Runs the production parser and coref worker, so it needs the `models` and
`coref` extras. Writes `corpus/` (gitignored).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from scripts.entity_extraction import save_chapters_json  # noqa: E402
from scripts.relationship_extraction import (  # noqa: E402
    _coref_worker,
    _pronouns_for_model,
    _resolve_coref_device,
)

BOOK = ROOT / "public_domain/lewis_carroll/alice/books/01-alice_in_wonderland.yaml"
CORPUS = Path(__file__).resolve().parent / "corpus"


def main() -> None:
    config = yaml.safe_load(BOOK.read_text(encoding="utf-8"))
    parsed = subprocess.run(
        [sys.executable, "scripts/parse_epub.py"],
        input=json.dumps({"additional_context": BOOK.read_text(encoding="utf-8")}),
        capture_output=True, text=True, cwd=ROOT, check=True,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    chapters = json.loads(parsed.stdout)["chapters"]
    CORPUS.mkdir(exist_ok=True)
    save_chapters_json(chapters, path=str(CORPUS / "chapters.json"))

    model = config["spacy_model"]
    pronouns = _pronouns_for_model(model)
    max_chars = int(config.get("coref_max_chars", 8000))
    device = _resolve_coref_device(config.get("coref_device"))
    resolved = {}
    for chapter in chapters:
        start = time.time()
        _, chapter_id, text = _coref_worker(
            (chapter["id"], chapter["content"], {}, model, max_chars, pronouns, device)
        )
        if text is None:
            sys.exit(f"coref produced nothing for {chapter_id}")
        resolved[chapter_id] = text
        print(f"{chapter_id}: {time.time() - start:.0f}s on {device}", flush=True)
    (CORPUS / "chapters_resolved.json").write_text(
        json.dumps({"chapters": resolved}, ensure_ascii=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
