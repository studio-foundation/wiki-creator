#!/usr/bin/env python3
"""Probe stage of the event-pages split (STU-2322): re-roll copied event pages.

Script executor interface: reads JSON from stdin, writes JSON to stdout.

Checks each attempt-1 event page (from the `event-pages-verdict` call) against the
copyright-check index of a copyrighted book's EPUB, and emits the ones that copy
it once more as `attempt: 2` items naming the copied passages, in plan order.
`needs_retry` is false when nothing was copied (or the book is public domain);
the following conditional `call: event-pages-retry-verdict` is then skipped.

Input:  { "additional_context": "<book yaml>",
          "all_stage_outputs": {"event-pages-verdict": {<map output>}} }
Output: { "items", "needs_retry" }
"""

import yaml

from scripts.generate_event_pages import run_probe
from wiki_creator import studio_io
from wiki_creator.page_templates import output_language


def main() -> None:
    payload = studio_io.read_payload()
    book_cfg = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    studio_io.write_output(run_probe(payload, book_cfg=book_cfg, language=output_language(book_cfg)))


if __name__ == "__main__":
    main()
