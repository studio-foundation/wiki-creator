"""Full-text search over a book's parsed chapters (STU-753), and the
deterministic evidence picker the entity trio's single-shot verdicts read
(`select_passages`, STU-2018).

The retrieval primitive an agentic point-query verdict searches with, instead
of receiving a pre-selected snippet pack. ``chapters.json`` (written by
``entity_extraction.save_chapters_json``) maps chapter id -> full chapter text;
this is the same artifact `relationship_extraction.py` already reads for
co-occurrence, so no new artifact is introduced.

A query is a literal, case-insensitive phrase — never a regex. The caller is
an LLM tool call: a regex engine let loose on model-shaped input is a
catastrophic-backtracking surface a substring search never opens.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

from wiki_creator.chapters import chapter_number
from wiki_creator.roster import fold_typography

MAX_RESULTS = 8
CONTEXT_CHARS = 300

# The smallest window any configured provider runs with: the athena-* Ollama
# variants pin num_ctx 32768, and Studio cannot report a provider's window. A
# quarter of it leaves the system prompt, the reply and the chars/4 estimate's
# error (a non-English text tokenizes denser) well inside the window.
CONTEXT_WINDOW_TOKENS = 32768
PASSAGE_TOKEN_BUDGET = CONTEXT_WINDOW_TOKENS // 4
MAX_PASSAGE_CHARS = 800
EXTRA_BUDGET_SHARE = 4  # `extra` passages take a quarter of the budget at most

_PARAGRAPH_RE = re.compile(r"\n\s*\n")


def load_chapters(processing_dir: Path | str) -> dict[str, str]:
    """This book's chapters as ``{chapter_id: text}``, or ``{}``.

    Prefers ``chapters_resolved.json`` (STU-763: coref-resolved text, pronouns
    replaced by canonical names) when present — a fact stated only through a
    pronoun then search-hits under the entity's own name. Falls back to
    ``chapters.json`` for a book that never ran coref.
    """
    for filename in ("chapters_resolved.json", "chapters.json"):
        chapters = _read_chapters(Path(processing_dir) / filename)
        if chapters is not None:
            return chapters
    return {}


def chapter_variants(processing_dir: Path | str) -> tuple[dict[str, str], dict[str, str]]:
    """The original chapters and the coref-resolved ones (``{}`` when absent)."""
    root = Path(processing_dir)
    return (
        _read_chapters(root / "chapters.json") or {},
        _read_chapters(root / "chapters_resolved.json") or {},
    )


def quote_surface(processing_dir: Path | str, *, coref: bool = True) -> str:
    """The text a verdict's quote may be verbatim in: the original chapters and
    the coref-resolved ones (STU-2008). Search runs on the resolved text, but a
    model quoting the book's real sentence must not fail the gate because coref
    rewrote its pronouns. ``coref=False``: the original chapters only (STU-2249)."""
    filenames = ("chapters.json", "chapters_resolved.json") if coref else ("chapters.json",)
    return "\n".join(
        full_text(_read_chapters(Path(processing_dir) / filename) or {})
        for filename in filenames
    )


def quote_paragraphs(processing_dir: Path | str) -> list[str]:
    """``quote_surface``'s text by paragraph, for a gate that reads a quote in context."""
    return [
        paragraph
        for chapters in chapter_variants(processing_dir)
        for text in chapters.values()
        for paragraph in _PARAGRAPH_RE.split(str(text or ""))
    ]


def _read_chapters(path: Path) -> dict[str, str] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    chapters = data.get("chapters") if isinstance(data, dict) else None
    return chapters if isinstance(chapters, dict) else None


def full_text(chapters: dict[str, str]) -> str:
    """Every chapter's text joined — the grounding surface a free-search verdict's
    quote must appear in (there is no pre-selected snippet pack to check against)."""
    return "\n".join(str(t) for t in (chapters or {}).values())


def search_chapters(
    chapters: dict[str, str],
    query: str,
    *,
    max_results: int = MAX_RESULTS,
    context_chars: int = CONTEXT_CHARS,
) -> list[dict]:
    """Up to ``max_results`` passages containing ``query``, latest chapter first.

    One match per chapter — the first occurrence. A name mentioned 40 times in
    one chapter is one passage to read, not 40; a character's fate is decided
    from where it is stated, and the agent can search again, narrower, if the
    first passage does not settle it. Latest-first mirrors `roster.latest_first`:
    for the temporal questions (status, affiliation) the passage that matters is
    the one nearest the end of the book.
    """
    needle = fold_typography(query).strip()
    if not needle:
        return []
    hits = []
    for chapter_id, text in (chapters or {}).items():
        text = str(text or "")
        pos = fold_typography(text).find(needle)
        if pos == -1:
            continue
        start = max(0, pos - context_chars // 2)
        end = min(len(text), pos + len(needle) + context_chars // 2)
        hits.append({"chapter_id": chapter_id, "text": text[start:end].strip()})
    hits.sort(key=lambda h: chapter_number(h["chapter_id"]) or 0, reverse=True)
    return hits[:max_results]


def estimate_tokens(text: str) -> int:
    return -(-len(text) // 4)


def _surface_pattern(surfaces: list[str]) -> re.Pattern | None:
    parts = sorted(
        {r"\s+".join(map(re.escape, fold_typography(s).split())) for s in surfaces if str(s or "").strip()},
        key=len,
        reverse=True,
    )
    return re.compile(r"\b(?:" + "|".join(parts) + r")\b") if parts else None


def _passage(paragraph: str, pos: int) -> str:
    """The paragraph, or a ``MAX_PASSAGE_CHARS`` window centred on the mention."""
    if len(paragraph) <= MAX_PASSAGE_CHARS:
        return paragraph
    start = max(0, min(pos - MAX_PASSAGE_CHARS // 2, len(paragraph) - MAX_PASSAGE_CHARS))
    return paragraph[start:start + MAX_PASSAGE_CHARS].strip()


def _mentions(text: str, pattern: re.Pattern) -> list[tuple[int, str]]:
    found = []
    for index, paragraph in enumerate(p.strip() for p in _PARAGRAPH_RE.split(str(text or ""))):
        match = pattern.search(fold_typography(paragraph))
        if match:
            found.append((index, _passage(paragraph, match.start())))
    return found


def _chapter_hits(
    original: dict[str, str], resolved: dict[str, str], pattern: re.Pattern
) -> list[tuple[int, str, list[tuple[int, str]]]]:
    """Per chapter, ``(order, chapter_id, [(paragraph_index, passage)])``: every
    paragraph matching ``pattern`` in the original text, plus each coref-resolved
    paragraph matching it where the original only had a pronoun (STU-763).

    Coref rewrites pronouns in place, so resolved paragraph ``i`` is original
    paragraph ``i``. A chapter whose paragraph count differs is not that
    rewrite (a stale ``chapters_resolved.json``), so it adds nothing."""
    chapters = []
    for order, chapter_id in enumerate(dict.fromkeys([*original, *resolved])):
        text, rewritten = original.get(chapter_id, ""), resolved.get(chapter_id, "")
        found = _mentions(text, pattern)
        if len(_PARAGRAPH_RE.split(text)) == len(_PARAGRAPH_RE.split(rewritten)):
            named = {index for index, _ in found}
            found += [hit for hit in _mentions(rewritten, pattern) if hit[0] not in named]
        found.sort(key=lambda hit: hit[0])
        chapters.append((order, chapter_id, found))
    return chapters


def _fill_budget(candidates: list[tuple], budget_tokens: int) -> list[dict]:
    """Take ``(rank, (order, index), chapter_id, text)`` candidates best rank
    first until the next would pass ``budget_tokens``; return them in book order."""
    picked, used, taken = [], 0, set()
    for _, position, chapter_id, text in sorted(candidates):
        cost = estimate_tokens(text)
        if position in taken or used + cost > budget_tokens:
            continue
        used += cost
        taken.add(position)
        picked.append((position, chapter_id, text))
    return [{"chapter": chapter_id, "text": text} for _, chapter_id, text in sorted(picked)]


def select_passages(
    original: dict[str, str],
    resolved: dict[str, str],
    name: str,
    aliases: list[str],
    keywords: list[str],
    *,
    extra: Sequence[tuple] = (),
    budget_tokens: int = PASSAGE_TOKEN_BUDGET,
) -> list[dict]:
    """The passages one verdict call reads about one character (STU-2018).

    Every paragraph naming ``name`` or an alias in the original chapters, plus
    each coref-resolved paragraph that names them where the original only had a
    pronoun (STU-763). Picked in rounds across chapters, latest chapter first in
    each round, paragraphs holding a slot ``keyword`` before the rest, until the
    next one would pass ``budget_tokens``. ``extra`` passages (`covering_passages`)
    come between the keyword ones and the rest, up to a quarter of the budget, unless
    the character's own passage comes from the same paragraph. Returned in book order. Deterministic:
    the engine's per-item resume keys on this list.
    """
    pattern = _surface_pattern([name, *aliases])
    if pattern is None:
        return []
    keyword_re = _surface_pattern(keywords)

    candidates = []
    for order, chapter_id, found in _chapter_hits(original, resolved, pattern):
        for tier in (True, False):
            tiered = [
                hit for hit in found
                if bool(keyword_re and keyword_re.search(fold_typography(hit[1]))) is tier
            ]
            for rank, (index, text) in enumerate(tiered):
                candidates.append(((0 if tier else 2, rank, -order), (order, index), chapter_id, text))
    own, room = {position for _, position, _, _ in candidates}, budget_tokens // EXTRA_BUDGET_SHARE
    for rank, (position, chapter_id, text) in enumerate(extra):
        cost = estimate_tokens(text)
        if position not in own and cost <= room:
            room -= cost
            candidates.append(((1, rank, 0), position, chapter_id, text))
    return _fill_budget(candidates, budget_tokens)


def covering_passages(chapters: dict[str, str], groups: list[list[str]]) -> list[tuple]:
    """Passages, latest first, that together show one surface of every group the
    book holds, as ``(position, chapter_id, text)``."""
    missing = [p for surfaces in groups if (p := _surface_pattern(surfaces))]
    picked: list[tuple] = []
    for order, (chapter_id, text) in reversed(list(enumerate(chapters.items()))):
        hits = {hit for pattern in missing for hit in _mentions(text, pattern)}
        for index, passage in sorted(hits, reverse=True):
            left = [p for p in missing if not p.search(fold_typography(passage))]
            if len(left) < len(missing):
                missing = left
                picked.append(((order, index), chapter_id, passage))
    return picked


def select_gap_passages(
    original: dict[str, str],
    resolved: dict[str, str],
    name: str,
    aliases: list[str],
    partners: dict[str, list[str]],
    *,
    budget_tokens: int = PASSAGE_TOKEN_BUDGET,
) -> list[dict]:
    """The passages one relation-reconciliation call reads about one gap (STU-2019).

    ``select_passages``' mentions of ``name`` or an alias, kept only where they
    also name a roster partner (``{canonical: surfaces}``). Partners are ranked
    by how many such paragraphs they share with the gap, and picked in rounds:
    each partner's first passage, then each one's second, each partner's own
    passages spread across chapters latest first, until ``budget_tokens``. So
    the top co-occurring partners are covered before any partner gets a second
    passage. Returned in book order; deterministic.
    """
    pattern = _surface_pattern([name, *aliases])
    if pattern is None:
        return []
    partner_res = {
        partner: regex
        for partner, surfaces in sorted(partners.items())
        if partner != name and (regex := _surface_pattern(surfaces))
    }

    shared: dict[str, list[tuple]] = {partner: [] for partner in partner_res}
    for order, chapter_id, found in _chapter_hits(original, resolved, pattern):
        for partner, regex in partner_res.items():
            both = [hit for hit in found if regex.search(fold_typography(hit[1]))]
            for rank, (index, text) in enumerate(both):
                shared[partner].append(((rank, -order), (order, index), chapter_id, text))

    ranked = sorted((p for p in shared if shared[p]), key=lambda p: (-len(shared[p]), p))
    candidates = []
    for partner_rank, partner in enumerate(ranked):
        for turn, (spread, position, chapter_id, text) in enumerate(sorted(shared[partner])):
            candidates.append(((turn, partner_rank, spread), position, chapter_id, text))
    return _fill_budget(candidates, budget_tokens)


def with_passages(
    rows: list[dict], processing_dir: Path | str, keywords: list[str], *, coref: bool = True
) -> list[dict]:
    """Each fan-out row with the passages its single verdict call reads.
    ``coref=False`` reads the original chapters only (STU-2249)."""
    original, resolved = chapter_variants(processing_dir)
    if not coref:
        resolved = {}
    return [
        {**row, "passages": select_passages(original, resolved, row["name"], row["aliases"], keywords)}
        for row in rows
    ]
