"""Shipped book YAMLs must run on a reader's ordinary machine."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_coref_books_use_one_worker() -> None:
    coref_books = []
    for path in sorted(ROOT.glob("public_domain/*/*/books/*.yaml")):
        book = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if book.get("coref") is True:
            coref_books.append((path.relative_to(ROOT), book.get("workers")))

    assert len(coref_books) >= 2, coref_books
    # Each coref worker loads its own model, about 3 GB apiece (STU-2255).
    assert [b for b in coref_books if b[1] != 1] == []


def test_input_template_uses_one_worker() -> None:
    template = ROOT / ".studio" / "inputs" / "book.input.yaml"
    book = yaml.safe_load(template.read_text(encoding="utf-8"))
    assert book["workers"] == 1
