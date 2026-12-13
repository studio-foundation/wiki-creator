"""STU-2318: a page that copies the copyrighted book is re-rolled once, then dropped.

LLM-free: the plan / probe / post walks run over synthesized map outputs, and the
EPUB the copyright index is built from is a fixture passage.
"""

import json

import pytest

import scripts.generate_wiki_pages as gwp
from scripts.assemble_wiki_pages import _filter_failed_pages, _read_pages
from scripts.generate_wiki_pages import plan_generation, post_generation, probe_generation
from wiki_creator.paths import BookPaths

PASSAGE = (
    "The colonel faced the firing squad and remembered the distant afternoon "
    "when his father took him to discover ice in the market of the village"
)
COPIED = f"## Biography\n\n{PASSAGE}."
CLEAN = "## Biography\n\nThe colonel recalls a childhood visit to see ice."


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(gwp, "load_epub_chapters", lambda _path: [{"id": "c1", "content": PASSAGE}])
    processing = tmp_path / "processing"
    wiki_inputs = tmp_path / "wiki_inputs"
    processing.mkdir()
    wiki_inputs.mkdir()
    (processing / "epub_data.json").write_text(json.dumps({"title": "Book", "chapters": []}), encoding="utf-8")
    entities = [
        {"canonical_name": name, "type": "PLACE", "importance": "figurant",
         "context_by_chapter": {"1": [f"{name} is a town."]}}
        for name in ("Macondo", "Riohacha")
    ]
    (wiki_inputs / "batch_0.json").write_text(json.dumps({"batch_id": "b1", "entities": entities}), encoding="utf-8")
    epub = tmp_path / "book.epub"
    epub.write_bytes(b"")
    paths = BookPaths(epub=epub, processing=processing, wiki_inputs=wiki_inputs, output=tmp_path / "output")
    return {"file_path": str(epub)}, paths


def _map_output(items, content_for):
    return {
        "total": len(items), "succeeded": len(items), "failed": 0, "resumed": 0,
        "results": [
            {"index": i, "status": "success", "run_id": f"r-{i}", "output": {
                "title": item["title"], "content": content_for(item), "infobox_fields": {},
                "categories": [], "valid": True, "errors": [], "error_codes": [], "feedback": "",
            }}
            for i, item in enumerate(items)
        ],
    }


def _copies_riohacha(item):
    return COPIED if item["title"] == "Riohacha" else CLEAN


def _pages(book_cfg, paths, second_content):
    items = plan_generation(book_cfg, paths)["items"]
    first = _map_output(items, _copies_riohacha)
    probe = probe_generation(book_cfg, paths, first)
    second = _map_output(probe["items"], second_content)
    post_generation(book_cfg, paths, first, second)
    return probe, {p.title: p for p in _read_pages(paths.processing / "wiki_pages.json")}


def test_a_copied_page_is_rerolled_as_attempt_2_and_the_paraphrase_kept(book):
    probe, pages = _pages(*book, second_content=lambda _item: CLEAN)

    assert probe["needs_retry"] is True
    [retry] = probe["items"]
    assert retry["title"] == "Riohacha"
    assert retry["attempt"] == 2
    assert "COPIED PASSAGES" in retry["prompt"]
    assert "the colonel faced the firing squad" in retry["prompt"]
    assert not pages["Riohacha"]._failed
    assert "childhood visit" in pages["Riohacha"].content


def test_a_page_copying_on_both_attempts_is_dropped_and_the_others_export(book):
    _probe, pages = _pages(*book, second_content=lambda _item: COPIED)

    assert pages["Riohacha"]._failed
    assert PASSAGE not in pages["Riohacha"].content
    exported = [p.title for p in _filter_failed_pages(list(pages.values()))]
    assert exported == ["Macondo"]


def test_a_public_domain_book_is_not_rerolled(book):
    book_cfg, paths = book
    items = plan_generation({**book_cfg, "public_domain": True}, paths)["items"]
    probe = probe_generation({**book_cfg, "public_domain": True}, paths, _map_output(items, _copies_riohacha))
    assert probe["needs_retry"] is False
