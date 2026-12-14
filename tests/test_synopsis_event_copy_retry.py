"""STU-2322: a synopsis or event page that copies the copyrighted book is re-rolled once, then dropped.

LLM-free: the probe / post stages run over synthesized map outputs, and the EPUB
the copyright index is built from is a fixture passage.
"""

import json

import pytest
import yaml

import scripts.generate_book_synopsis as gbs
import scripts.generate_event_pages as gep
import scripts.generate_wiki_pages as gwp
from scripts.assemble_wiki_pages import _load_extra_pages, _load_synopsis_page

PASSAGE = (
    "The colonel faced the firing squad and remembered the distant afternoon "
    "when his father took him to discover ice in the market of the village"
)
COPIED = f"## Synopsis\n\n{PASSAGE}."
CLEAN = "## Synopsis\n\nThe colonel recalls a childhood visit to see ice."


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(gwp, "load_epub_chapters", lambda _path: [{"id": "c1", "content": PASSAGE}])
    epub = tmp_path / "library" / "author" / "series" / "books" / "book.epub"
    epub.parent.mkdir(parents=True)
    epub.write_bytes(b"")
    processing = tmp_path / "library" / "author" / "series" / "processing_output" / "book"
    processing.mkdir(parents=True)
    (processing / "epub_data.json").write_text(json.dumps({"title": "Book"}), encoding="utf-8")
    events = [
        {"event_id": f"e_ch{ch}_0", "chapter": ch, "description": description,
         "participants": ["Aureliano"], "places": ["Macondo"], "outcome": None,
         "salience": 0.9, "source_bullets": [f"C{ch}: x"]}
        for ch, description in ((1, "Aureliano discovers ice"), (2, "Aureliano faces the firing squad"))
    ]
    (processing / "events.json").write_text(json.dumps({"events": events}), encoding="utf-8")
    book_cfg = {"file_path": str(epub), "output_language": "en", "language": "en"}
    return book_cfg, processing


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


def _payload(book_cfg, outputs):
    return {"additional_context": yaml.safe_dump(book_cfg), "all_stage_outputs": outputs}


def _run(module, book_cfg, first_items, first_content, second_content):
    lang = "en"
    first = _map_output(first_items, first_content)
    probe = module.run_probe(_payload(book_cfg, {module.VERDICT_STAGE: first}), book_cfg=book_cfg, language=lang)
    outputs = {module.VERDICT_STAGE: first}
    if probe["needs_retry"]:
        outputs[module.RETRY_STAGE] = _map_output(probe["items"], second_content)
    module.run_post(_payload(book_cfg, outputs), book_cfg=book_cfg, language=lang)
    return probe


def _synopsis_items(book_cfg, processing):
    item_input, _entity, _forbidden = gbs.build_synopsis_item(
        gbs.read_events(processing), book_title="Book", book_cfg=book_cfg, language="en"
    )
    return [item_input]


def _event_items(book_cfg, processing):
    planned, _meta = gep.plan_event_pages(processing, book_cfg=book_cfg, language="en")
    return [{"title": title} for _event, title in planned]


def _copies_firing_squad(item):
    return COPIED if "firing squad" in item["title"] else CLEAN


def test_a_copied_synopsis_is_rerolled_as_attempt_2_and_the_paraphrase_kept(book):
    book_cfg, processing = book
    probe = _run(gbs, book_cfg, _synopsis_items(*book), lambda _i: COPIED, lambda _i: CLEAN)

    [retry] = probe["items"]
    assert retry["attempt"] == 2
    assert "COPIED PASSAGES" in retry["prompt"]
    assert "the colonel faced the firing squad" in retry["prompt"]
    page = _load_synopsis_page(processing)
    assert "childhood visit" in page["content"]


def test_a_synopsis_copying_on_both_attempts_is_dropped(book):
    book_cfg, processing = book
    _run(gbs, book_cfg, _synopsis_items(*book), lambda _i: COPIED, lambda _i: COPIED)

    data = json.loads((processing / "book_synopsis.json").read_text(encoding="utf-8"))
    assert data["page"]["_failed"]
    assert PASSAGE not in data["page"]["content"]
    assert _load_synopsis_page(processing) is None


def test_a_clean_synopsis_needs_no_retry(book):
    book_cfg, processing = book
    probe = _run(gbs, book_cfg, _synopsis_items(*book), lambda _i: CLEAN, lambda _i: COPIED)

    assert probe == {"items": [], "needs_retry": False}
    assert "childhood visit" in _load_synopsis_page(processing)["content"]


def test_a_copied_event_page_is_rerolled_as_attempt_2_and_the_paraphrase_kept(book):
    book_cfg, processing = book
    probe = _run(gep, book_cfg, _event_items(*book), _copies_firing_squad, lambda _i: CLEAN)

    [retry] = probe["items"]
    assert retry["title"] == "Aureliano faces the firing squad"
    assert retry["attempt"] == 2
    assert "the colonel faced the firing squad" in retry["prompt"]
    pages = {p["title"]: p for p in _load_extra_pages(processing, "event_pages.json", "event pages")}
    assert "childhood visit" in pages["Aureliano faces the firing squad"]["content"]
    assert set(pages) == {"Aureliano discovers ice", "Aureliano faces the firing squad"}


def test_an_event_page_copying_on_both_attempts_is_dropped_and_the_others_export(book):
    book_cfg, processing = book
    _run(gep, book_cfg, _event_items(*book), _copies_firing_squad, lambda _i: COPIED)

    exported = _load_extra_pages(processing, "event_pages.json", "event pages")
    assert [p["title"] for p in exported] == ["Aureliano discovers ice"]
    assert all(PASSAGE not in p["content"] for p in exported)


def test_a_public_domain_book_is_not_rerolled(book):
    book_cfg, processing = book
    book_cfg = {**book_cfg, "public_domain": True}
    first = _map_output(_event_items(book_cfg, processing), lambda _i: COPIED)
    probe = gep.run_probe(_payload(book_cfg, {gep.VERDICT_STAGE: first}), book_cfg=book_cfg, language="en")
    assert probe == {"items": [], "needs_retry": False}
