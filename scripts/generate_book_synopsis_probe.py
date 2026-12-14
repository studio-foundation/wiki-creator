#!/usr/bin/env python3
"""Probe stage of the book-synopsis split (STU-2322): re-roll a copied synopsis.

Script executor interface: reads JSON from stdin, writes JSON to stdout.

Checks the attempt-1 synopsis (from the `book-synopsis-verdict` call) against the
copyright-check index of a copyrighted book's EPUB, and emits it once more as an
`attempt: 2` item naming the copied passages. `needs_retry` is false when nothing
was copied (or the book is public domain); the following conditional `call:
book-synopsis-retry-verdict` is then skipped.

Input:  { "additional_context": "<book yaml>",
          "all_stage_outputs": {"book-synopsis-verdict": {<map output>}} }
Output: { "items", "needs_retry" }
"""

import yaml

from scripts.generate_book_synopsis import run_probe
from wiki_creator import studio_io
from wiki_creator.lang import book_language


def main() -> None:
    payload = studio_io.read_payload()
    book_cfg = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    studio_io.write_output(run_probe(payload, book_cfg=book_cfg, language=book_language(book_cfg)))


if __name__ == "__main__":
    main()
