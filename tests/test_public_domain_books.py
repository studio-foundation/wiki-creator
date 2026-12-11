"""Shipped book YAMLs must run on a reader's ordinary machine."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_no_book_yaml_carries_workers() -> None:
    paths = [
        *ROOT.glob("public_domain/*/*/books/*.yaml"),
        *ROOT.glob("library/*/*/books/*.yaml"),
        ROOT / ".studio" / "inputs" / "book.input.yaml",
    ]
    books = {p: yaml.safe_load(p.read_text(encoding="utf-8")) or {} for p in paths}

    assert any(b.get("coref") is True for b in books.values())
    # The worker count is a property of the machine, not the novel (STU-2260).
    assert [p.relative_to(ROOT) for p, b in books.items() if "workers" in b] == []
