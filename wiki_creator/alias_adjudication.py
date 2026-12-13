"""Decide which PERSON entities are one character under two names.

The lexical detectors in alias-resolution all ask the same question — does some
sentence hold both names in a fixed shape? STU-538 measured that shape's yield
over the library: 340 hits, 0 true positives. What it cannot ask is the question
a reader answers without noticing: given everything these two names are used for,
is this one person?

So the classifier sees the whole PERSON roster at once, and per entity the
passages that set another name close to its own. Those are the sentences that carry
identity evidence at all — a sentence naming nobody else can only confirm that the entity
exists. On Throne of Glass this keeps `Lillian Gordaina was Celaena Sardothien`
for both entities of the pair, inside a 14k-token payload for a 38-entity roster.

Every helper here fails toward NOT merging. The asymmetry is STU-538's: a false
merge invents a character that never existed, deletes a real one, and
`Registry.accumulate` propagates it to every later tome; a false negative leaves
two pages that are each individually correct.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from pathlib import Path

from wiki_creator.canonicalize import fold_tokens
from wiki_creator.roster import normalize

SNIPPETS_PER_ENTITY = 5
SNIPPET_CHARS = 300
# Ozma of Oz renames "Bill" to "Billina" 354 characters past the last Bill span.
SPAN_WINDOW_CHARS = 2 * SNIPPET_CHARS

_WHITESPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"\w+")


def _normalize(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip().casefold()


def _names_re(names: Iterable[str]) -> re.Pattern[str]:
    """Longest name first, so ``King Dox`` is never read as a mention of ``King``."""
    ordered = sorted({n for n in names if n}, key=len, reverse=True)
    return re.compile(
        r"(?<!\w)(?:" + "|".join(map(re.escape, ordered)) + r")(?!\w)", re.IGNORECASE
    )


def _clip(snippet: str, start: int, end: int) -> str:
    """The SNIPPET_CHARS of ``snippet`` around the span, cut between words."""
    if len(snippet) <= SNIPPET_CHARS:
        return snippet
    margin = max(0, SNIPPET_CHARS - (end - start)) // 2
    low = max(0, min(start - margin, len(snippet) - SNIPPET_CHARS))
    if low:
        low = min(start, snippet.find(" ", low) + 1)
    return snippet[low:low + SNIPPET_CHARS]


def mention_windows(spans_by_chapter: dict, chapters: dict[str, str]) -> list[str]:
    """The text around every mention span, cut from the chapter its offsets index.

    Extraction keeps only three contexts per chapter, so a name whose kept contexts
    name no one else still sits next to another name further on (STU-2307).
    """
    return [
        chapters[chapter][max(0, span.start - SPAN_WINDOW_CHARS):span.end + SPAN_WINDOW_CHARS]
        for chapter, spans in spans_by_chapter.items() if chapter in chapters
        for span in spans
    ]


def select_snippets(
    snippets: list[str],
    own_names: set[str],
    roster_names: set[str],
    connectors: Iterable[str] = (),
) -> list[str]:
    """The passages that name another character, those that may bind two names first.

    Two names of one character sit side by side ("Nick Chopper, the Emperor of the
    Winkies"), so a passage ranks by the words between an own name and the other one,
    then by how few characters it names: a guest list names everyone and binds no one.
    Names held together by a connector ("Dorothy and Toto") are two people. Each other
    name gets its closest passage before any gets a second, or one companion would
    take every slot.
    """
    own = {_normalize(n) for n in own_names}
    pattern = _names_re(roster_names | own_names)
    connector_words = {c.casefold() for c in connectors}
    closest: list[tuple[tuple[float, int, int], str, str]] = []
    for index, snippet in enumerate(dict.fromkeys(snippets)):
        own_spans: list[tuple[int, int, str]] = []
        other_spans: list[tuple[int, int, str]] = []
        for match in pattern.finditer(snippet):
            name = _normalize(match.group())
            spans = own_spans if name in own else other_spans
            spans.append((match.start(), match.end(), name))
        people = {name for *_, name in other_spans}
        for other in people:
            gap, start, end = math.inf, 0, 0
            for o_start, o_end, name in other_spans:
                if name != other:
                    continue
                if not own_spans and gap == math.inf:
                    start, end = o_start, o_end
                for s_start, s_end, _ in own_spans:
                    between = snippet[min(o_end, s_end):max(o_start, s_start)]
                    words = _WORD_RE.findall(between.casefold())
                    coordinated = "&" in between or connector_words.intersection(words)
                    distance = math.inf if coordinated else len(words)
                    if distance < gap or end == 0:
                        gap, start, end = distance, min(o_start, s_start), max(o_end, s_end)
            closest.append(((gap, len(people), index), other, _clip(snippet, start, end)))
    closest.sort(key=lambda row: row[0])

    named: set[str] = set()
    first_of_each: list[tuple[tuple[float, int, int], str, str]] = []
    rest: list[tuple[tuple[float, int, int], str, str]] = []
    for row in closest:
        (rest if row[1] in named else first_of_each).append(row)
        named.add(row[1])
    shown: dict[int, str] = {}
    for (_, _, index), _, text in [*first_of_each, *rest]:
        # Overlapping mention windows clip to the same passage.
        if text not in shown.values():
            shown.setdefault(index, text)
    return list(shown.values())[:SNIPPETS_PER_ENTITY]


def is_shared_title(name: str, roster_names: Iterable[str], texts: Iterable[str]) -> bool:
    """True when ``texts`` give the bare title ``name`` (a canonical key) to several people.

    ``texts`` are the chapters the title is mentioned in: "King Dox" and "King
    Kik-a-bray" both wear the one ``King`` was extracted from, so no merge of that
    entity is right (STU-2275). A bearer is a name right after the title, or a roster
    name built on it ("Nome King").
    """
    title = fold_tokens(name)
    built_on_it = {
        tuple(fold_tokens(n)) for n in roster_names
        if set(title) < set(fold_tokens(n))
    }
    # Not IGNORECASE: in a capitals-only heading every next word looks like a name.
    worn_by = re.compile(
        rf"(?<!\w)(?:{re.escape(name)}|{re.escape(name.capitalize())})\s+([^\W\d_a-z][\w-]+)"
    )
    bearers: set[tuple[str, ...]] = set()
    for text in texts:
        bearers.update(tuple(fold_tokens(m)) for m in worn_by.findall(text))
        folded = f" {' '.join(fold_tokens(text))} "
        bearers.update(
            tuple(t for t in tokens if t not in title)
            for tokens in built_on_it if f" {' '.join(tokens)} " in folded
        )
    # "King Dox" read as a name after the title and as a roster name is one bearer.
    heads = {bearer[:1] for bearer in bearers if bearer}
    return len(heads) > 1


def binding_passage(
    side_a: list[str],
    side_b: list[str],
    snippets: Iterable[str],
    determiners: Iterable[str],
    *,
    comma: bool = False,
    connectors: Iterable[str] = (),
    renamings: Iterable[str] = (),
) -> str | None:
    """The shown passage that sets one side's name right against the other's.

    The second try for a merge whose own quote missed a name. Both names in one passage
    is too weak here: two characters who meet always share one, so it would revive
    exactly the false merges STU-2009 refuses. Only "Polly the Rainbow's Daughter" or
    "Polychrome — the Rainbow's Daughter" counts. A comma is also how lists
    and vocatives read, so it counts (``comma``) only in a quote the judge chose,
    and never after another list item ("Dorothy, Polly, the Rainbow's Daughter").
    A bare space also reads a double object ("showed Dorothy the Scarecrow"), so it
    counts only after punctuation or one of ``connectors`` (STU-2286), and not after
    a connector closing a list a lowercase word governs ("showed Toto and Dorothy
    the Scarecrow", "showed the dog and Dorothy the Scarecrow"). No form binds
    a name followed by a possessive ("gave Polly the Emperor's crown").
    A passage giving one name as the other's binds too (STU-2308): ``renamings``
    are the language's templates for it ("isn't {a}, it's {b}"), ``...`` a gap of at most 120 characters, so two
    clauses far apart in one snippet do not bind.
    """
    dets = {d.casefold() for d in determiners}
    articles = "|".join(map(re.escape, sorted(dets, key=len, reverse=True)))
    if not articles:
        return None
    lead = re.compile(rf"(?:{articles})\s+", re.IGNORECASE)

    def alternation(names: list[str]) -> str:
        bare = {lead.sub("", n, count=1) if lead.match(n) else n for n in names if n}
        return "|".join(map(re.escape, sorted(bare, key=len, reverse=True)))

    a, b = alternation(side_a), alternation(side_b)
    if not a or not b:
        return None
    allowed = {c.casefold() for c in connectors}
    word_before = re.compile(r"([^\W\d_]+)\s+$")

    def governed_list(before: str) -> bool:
        tokens = re.findall(r"[\w'’-]+|[^\w\s]", before)[:-1]
        items = 0
        while tokens:
            if tokens[-1] == "," or tokens[-1][:1].isupper():
                items += tokens.pop() != ","
                continue
            # "the dog", "the old dog": a lowercase item opens on a determiner.
            head = next((i for i in (-2, -3) if len(tokens) >= -i
                         and tokens[i].casefold() in dets
                         and all(t[:1].islower() for t in tokens[i:])), None)
            if head is None:
                break
            del tokens[head:]
            items += 1
        return bool(items and tokens and tokens[-1][:1].islower()
                    and tokens[-1].casefold() not in allowed)

    joins = {"dash": r"\s*(?:—|–|--)\s*", "space": r"\s+"}
    if comma:
        joins["comma"] = r"\s*,\s*"
    pairs = {
        form: re.compile(
            rf"(?<!\w)(?:(?:{a}){join}(?:{articles})\s+(?:{b})"
            rf"|(?:{b}){join}(?:{articles})\s+(?:{a}))(?!\w)(?!['’]s(?!\w))",
            re.IGNORECASE,
        )
        for form, join in joins.items()
    }

    def slot(names: list[str]) -> str:
        return rf"[\"']?(?<!\w)(?:{alternation([normalize(n) for n in names])})(?!\w)"

    renamed = [
        re.compile(
            "".join(
                slot(x if part == "{a}" else y) if part in ("{a}", "{b}")
                else ".{0,120}?" if part.strip() == "..."
                else re.sub(r"(?:\\ )+", r"\\s+", re.escape(part))
                for part in re.split(r"(\{a\}|\{b\}|\s*\.\.\.\s*)", normalize(template))
                if part
            ),
            re.IGNORECASE | re.DOTALL,
        )
        for template in renamings
        for x, y in ((side_a, side_b), (side_b, side_a))
    ]

    def binds(snippet: str) -> bool:
        if any(pattern.search(normalize(snippet)) for pattern in renamed):
            return True
        for form, pair in pairs.items():
            for match in pair.finditer(snippet):
                before = snippet[: match.start()]
                if form == "comma" and before.rstrip().endswith(","):
                    continue
                word = word_before.search(before)
                if form == "space" and word and (
                    word[1].casefold() not in allowed or governed_list(before)
                ):
                    continue
                return True
        return False

    return next((s for s in snippets if binds(s)), None)


def roster_rows(
    entities: list[dict], contexts: dict[str, list[str]], connectors: Iterable[str] = ()
) -> list[dict]:
    """One row per PERSON entity — the roster the classifier sees.

    `contexts` maps canonical_name -> that entity's mention snippets.
    """
    names_by_entity = {
        entity["canonical_name"]: set(entity.get("aliases", [])) | {entity["canonical_name"]}
        for entity in entities
    }
    roster_names = {n for names in names_by_entity.values() for n in names}
    return [
        {
            "name": entity["canonical_name"],
            "aliases": sorted(names_by_entity[entity["canonical_name"]] - {entity["canonical_name"]}),
            "snippets": select_snippets(
                contexts.get(entity["canonical_name"], []),
                names_by_entity[entity["canonical_name"]],
                roster_names,
                connectors,
            ),
        }
        for entity in entities
    ]


def render_roster(rows: list[dict]) -> str:
    blocks = []
    for row in rows:
        header = row["name"]
        if row["aliases"]:
            header += f" (also called: {', '.join(row['aliases'])})"
        lines = [f"## {header}"]
        lines.extend(f"- {snippet}" for snippet in row["snippets"])
        if not row["snippets"]:
            lines.append("- (no snippet names another character)")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def parse_merge_verdict(payload: object, rows: list[dict]) -> list[dict]:
    """Map the classifier's reply to verified merge pairs. Unparseable input merges nothing.

    A pair survives only when both names are on the roster and the quote it cites
    is verbatim in the snippets we showed for one of the two. The model has read
    these novels; without this check a merge can come from its memory of the plot
    rather than from the text this run extracted, and there would be no way to
    tell the two apart afterwards.
    """
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return []
    if not isinstance(payload, dict):
        return []
    entries = payload.get("merge")
    if not isinstance(entries, list):
        return []

    snippets_by_name = {row["name"]: [_normalize(s) for s in row["snippets"]] for row in rows}
    verified: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name_a = str(entry.get("a", "")).strip()
        name_b = str(entry.get("b", "")).strip()
        quote = _normalize(str(entry.get("quote", "")))
        if name_a not in snippets_by_name or name_b not in snippets_by_name or name_a == name_b:
            continue
        if not quote:
            continue
        if not any(
            quote in snippet
            for snippet in snippets_by_name[name_a] + snippets_by_name[name_b]
        ):
            continue
        key = (min(name_a, name_b), max(name_a, name_b))
        if key in seen:
            continue
        seen.add(key)
        verified.append({
            "a": name_a,
            "b": name_b,
            "quote": str(entry.get("quote", "")).strip(),
            "reason": str(entry.get("reason", "") or "").strip(),
        })
    return verified


def load_cached_merges(path: Path | str, rows: list[dict]) -> list[dict] | None:
    """Cached verdict for exactly this roster, or None.

    Keyed on the rows themselves: the roster changes with WIKI_MAX_CHAPTERS and
    with every upstream extraction fix, and a verdict returned for a different
    roster must not be replayed onto it.
    """
    try:
        cached = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cached, dict) or cached.get("roster") != rows:
        return None
    merges = cached.get("merge")
    return merges if isinstance(merges, list) else None


def save_merge_cache(path: Path | str, rows: list[dict], merges: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"roster": rows, "merge": merges}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
