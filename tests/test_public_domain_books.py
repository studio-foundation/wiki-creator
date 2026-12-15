"""Shipped book YAMLs must run on a reader's ordinary machine."""

from pathlib import Path

import yaml
from ebooklib import epub as epub_lib

from wiki_creator.lang import book_language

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


def test_every_book_reads_its_epub_in_the_epub_language() -> None:
    # Notre-Dame's English epub under a French model and French cue words typed
    # Paris PERSON: "Notre-Dame" fed the person cue "dame" and "in Paris" matched
    # no French place preposition (STU-2327).
    mismatched = []
    for path in sorted(ROOT.glob("public_domain/*/*/books/*.yaml")):
        config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        epub = epub_lib.read_epub(str(ROOT / config["file_path"]))
        epub_language = epub.get_metadata("DC", "language")[0][0].split("-")[0].lower()
        if epub_language != book_language(config):
            mismatched.append((path.relative_to(ROOT), epub_language, book_language(config)))

    assert mismatched == []
