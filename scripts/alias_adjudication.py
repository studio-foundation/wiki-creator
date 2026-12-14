#!/usr/bin/env python3
"""
Stage: alias-adjudication — merge the alias pairs no lexical rule can see.

Script executor interface: reads JSON from stdin, writes JSON to stdout.

Post-step of the alias-adjudication split (STU-589). The LLM verdict arrives
from the `call: alias-adjudication-verdict` stage (native invocation, no
subprocess); this stage parses it, caches it, and re-emits the alias-resolution
payload with contextually-adjudicated PERSON merges applied. It is a separate
stage precisely because it is the only part of resolution that needs the
network: alias-resolution stays deterministic and offline, so `make golden`
and `make smoke` remain LLM-free by construction (STU-529).

Input:  { "all_stage_outputs": {"alias-resolution": {...}, "alias-adjudication-verdict": {...}} }
Output: the alias-resolution payload, merges applied.
"""

import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import yaml

from scripts.alias_resolution import _gather_contexts, _merge_entities
from wiki_creator import studio_io
from wiki_creator.alias_adjudication import (
    binding_passage,
    is_shared_title,
    load_cached_merges,
    mention_windows,
    parse_merge_verdict,
    roster_rows,
    save_merge_cache,
)
from wiki_creator.book_search import chapter_variants
from wiki_creator.canonicalize import canonical_key, is_bare_role, is_person_title
from wiki_creator.entity_taxonomy import full_registry_files
from wiki_creator.lang import infer_language, load_lang_config
from wiki_creator.roster import quote_names_entity
from wiki_creator.tokens import contains_token_run

VERDICT_STAGE = "alias-adjudication-verdict"
FLANK_CHARS = 40
_WORDS_BEFORE = re.compile(r"(?:\w+\s+){1,2}$")
_WORD_AFTER = re.compile(r"\s+\w+")


def load_mentions(processing_dir: Path) -> dict:
    """Every type's mentions, not only PERSON's: a retagged title was extracted elsewhere."""
    mentions: dict = {}
    for _, filename, json_key in full_registry_files():
        path = processing_dir / filename
        if path.exists():
            mentions.update(studio_io.load_full_file(path, json_key))
    return mentions


def type_bare_titles(entities: list[dict], lang_cfg: dict) -> list[dict]:
    """Type a bare title PERSON now: entity-classification would, after the judge ran."""
    person_names = {e["canonical_name"] for e in entities if e.get("type") == "PERSON"}
    return [
        {**e, "type": "PERSON"}
        if e["canonical_name"] not in person_names and _is_bare_title(e, lang_cfg)
        else e
        for e in entities
    ]


def _is_bare_title(entity: dict, lang_cfg: dict) -> bool:
    determiners = lang_cfg.get("determiners", [])
    names = [entity["canonical_name"], *entity.get("aliases", [])]
    return all(
        is_person_title(
            canonical_key(name, determiners),
            [canonical_key(word) for word in lang_cfg.get("person_cue_words", [])],
            lang_cfg.get("pronouns", []),
        )
        for name in names
    )


def judged_persons(
    entities: list[dict], mentions: dict, processing_dir: Path, lang_cfg: dict
) -> list[dict]:
    """The PERSON entities a merge may involve: all but the titles several people wear."""
    persons = [
        entity for entity in entities
        if entity.get("type") == "PERSON" and entity.get("relevant", True)
    ]
    chapters, _ = chapter_variants(processing_dir)
    determiners = lang_cfg.get("determiners", [])
    roster_names = {
        canonical_key(name, determiners)
        for e in persons for name in [e["canonical_name"], *e.get("aliases", [])]
    }

    def shared(entity: dict) -> bool:
        if not _is_bare_title(entity, lang_cfg):
            return False
        read = {
            chapter
            for source_id in entity.get("source_ids", []) if source_id in mentions
            for chapter in mentions[source_id].mentions_by_chapter
        }
        return is_shared_title(
            canonical_key(entity["canonical_name"], determiners),
            roster_names,
            [chapters[chapter] for chapter in sorted(read) if chapter in chapters],
        )

    judged = []
    for entity in persons:
        if shared(entity):
            print(
                f"[alias-adjudication] {entity['canonical_name']} left out: "
                "several people wear this title",
                file=sys.stderr,
            )
        else:
            judged.append(entity)
    return judged


def judged_rows(
    persons: list[dict], mentions: dict, lang_cfg: dict, chapters: dict[str, str]
) -> list[dict]:
    """The roster both halves of the split key their cache on."""
    return roster_rows(
        persons,
        {e["canonical_name"]: _snippet_candidates(e, mentions, chapters) for e in persons},
        lang_cfg.get("coordination_connectors", []),
    )


def _snippet_candidates(entity: dict, mentions: dict, chapters: dict[str, str]) -> list[str]:
    """A window around every mention, or the kept contexts on an artifact without spans."""
    windows = [
        window
        for source_id in entity.get("source_ids", []) if source_id in mentions
        for window in mention_windows(mentions[source_id].mention_spans_by_chapter, chapters)
    ]
    return windows or _gather_contexts(entity, mentions)


def _mention_flanks(entity: dict, mentions: dict, chapters: dict[str, str]) -> list[str]:
    """Each mention with two words before it and one after.

    The kept contexts stand in on an artifact without spans.

    One slice per span, not a window: windows overlap, so a mention would count once
    per window, and a window edge can cut a mention off from the word it modifies (STU-2316).
    """
    flanks = []
    for source_id in entity.get("source_ids", []):
        if source_id not in mentions:
            continue
        for chapter, spans in mentions[source_id].mention_spans_by_chapter.items():
            text = chapters.get(chapter)
            if text is None:
                continue
            for span in spans:
                before = _WORDS_BEFORE.search(text, max(0, span.start - FLANK_CHARS), span.start)
                after = _WORD_AFTER.match(text, span.end, span.end + FLANK_CHARS)
                flanks.append(text[
                    before.start() if before else span.start:after.end() if after else span.end
                ])
    return flanks or _gather_contexts(entity, mentions)


def language_config(ctx: dict) -> dict:
    categories = ctx.get("export", {}).get("categories", {})
    language = categories.get("language") or infer_language(ctx.get("spacy_model", ""))
    return load_lang_config(language) if language else {}


def _unnamed_sides(
    quote: str, sides: dict[str, list[str]], lang_cfg: dict, role_words: Sequence[str] = ()
) -> list[str]:
    """The sides of a merge pair its quote does not name; empty when it binds them.

    ``sides`` maps each canonical name to its surfaces (canonical name first).
    Names also match with their leading article stripped (``The Witch`` in
    "the White Witch"). A first-person self-introduction naming one side
    ("I'm Neal") binds both: its speaker is the other side, never named.
    A side with a proper name is named only by it: a rank it also carries
    ("Captain General" beside "General Blug") is worn by others too (STU-2313).
    """
    sides = {name: _proper_surfaces(surfaces, role_words, lang_cfg) for name, surfaces in sides.items()}
    if _self_introduced(quote, sides, lang_cfg):
        return []
    return [
        name for name, surfaces in sides.items()
        if not quote_names_entity(quote, surfaces[0], surfaces[1:])
        and not _named(quote, surfaces, lang_cfg)
    ]


def _proper_surfaces(surfaces: list[str], role_words: Sequence[str], lang_cfg: dict) -> list[str]:
    determiners = lang_cfg.get("determiners", [])
    proper = [s for s in surfaces if not is_bare_role(s, role_words, determiners)]
    return proper or surfaces


def _named(quote: str, surfaces: list[str], lang_cfg: dict, intro: str = "") -> bool:
    quote_key = canonical_key(quote)
    determiners = lang_cfg.get("determiners", [])
    return any(
        contains_token_run(quote_key, f"{canonical_key(intro)} {key}", boundary="word")
        for key in (canonical_key(surface, determiners) for surface in surfaces)
        if key
    )


def _self_introduced(quote: str, sides: dict[str, list[str]], lang_cfg: dict) -> bool:
    return any(
        _named(quote, surfaces, lang_cfg, intro)
        for surfaces in sides.values()
        for intro in lang_cfg.get("self_introductions", [])
    )


def _coordinated(quote: str, sides: dict[str, list[str]], lang_cfg: dict) -> bool:
    """True when the quote joins the two names with "and": it lists two people.

    "Bert and Bill stopped fighting" and "King Dox of Foxville and King Kik-a-bray"
    both name the two sides, so the STU-2009 gate let them merge (STU-2275).
    """
    connectors = {c.casefold() for c in lang_cfg.get("coordination_connectors", [])}
    side_a, side_b = (
        "|".join(re.escape(s) for s in sorted(set(names), key=len, reverse=True))
        for names in sides.values()
    )
    pair = re.compile(
        rf"(?<!\w)(?:{side_a})(?!\w)(.{{0,60}}?)(?<!\w)(?:{side_b})(?!\w)"
        rf"|(?<!\w)(?:{side_b})(?!\w)(.{{0,60}}?)(?<!\w)(?:{side_a})(?!\w)",
        re.IGNORECASE | re.DOTALL,
    )
    return any(
        "&" in between or connectors.intersection(re.findall(r"\w+", between.casefold()))
        for match in pair.finditer(quote)
        for between in match.groups() if between is not None
    )


def _binds(quote: str, sides: dict[str, list[str]], lang_cfg: dict) -> bool:
    """True when the quote says the two names are one, beyond naming them both."""
    side_a, side_b = sides.values()
    return _self_introduced(quote, sides, lang_cfg) or _binding_passage(
        side_a, side_b, [quote], lang_cfg, comma=True
    ) is not None


def _binding_passage(
    side_a: list[str], side_b: list[str], snippets: list[str], lang_cfg: dict, comma: bool = False
) -> str | None:
    return binding_passage(
        side_a,
        side_b,
        snippets,
        lang_cfg.get("determiners", []),
        comma=comma,
        connectors=[
            *lang_cfg.get("coordination_connectors", []),
            *lang_cfg.get("place_prepositions", []),
        ],
        renamings=lang_cfg.get("renamings", []),
    )


def _attributive_only(surfaces: list[str], contexts: list[str], lang_cfg: dict) -> bool:
    """True when every mention of the side sits between a determiner and a noun.

    That is a word modifying a noun ("the little Kansas girl", "a Kansas farmer"),
    not a name standing for a person (STU-2023). A function word after it ("the
    Queen of Ev and her") is a name continuing its clause. Without the determiner
    the next word is as likely a verb ("and Kansas laughed", STU-2324), so at most
    one adjective may sit between them. No mention is no evidence.
    """
    function_words = {
        word for key in (
            "determiners", "coordination_connectors", "name_connectors",
            "place_prepositions", "pronouns",
        )
        for word in lang_cfg.get(key, [])
    }
    names = "|".join(re.escape(surface) for surface in surfaces if surface)
    mention = re.compile(rf"(?<!\w)(?:{names})(?!\w)")
    determiners = "|".join(re.escape(word) for word in lang_cfg.get("determiners", []))
    flanked = re.compile(
        rf"(?<![^\W\d_])(?:{determiners})\s+(?:[a-z]+\s+)?(?:{names})\s+([a-z]+)(?!\w)"
    )
    mentions = sum(len(mention.findall(text)) for text in contexts)
    modifying = sum(
        next_word not in function_words
        for text in contexts
        for next_word in flanked.findall(text)
    )
    return mentions > 0 and mentions == modifying


def _apply_merges(
    entities: list[dict],
    persons: list[dict],
    merges: list[dict],
    persons_full: dict,
    role_words: list[str],
    lang_cfg: dict,
    snippets: dict[str, list[str]],
    chapters: dict[str, str],
) -> list[dict]:
    """Fold each merge pair into one entity, keeping roster order.

    A quote that joins the two names with "and" lists two people. A name merges a
    second time (Polychrome, Polly and the Rainbow's Daughter are one character) only
    on a quote or a shown passage that binds the pair, and never when it is a bare title:
    a title that names two others names two people. A merge whose quote does not name both sides is
    skipped (STU-2009): a sentence naming one of them cannot bind the two. Another
    shown passage that does bind them stands in for it (STU-2275).
    So is a side the book only ever uses before a noun, like Kansas in "the
    Kansas girl" (STU-2023): an epithet built on a place is not another name.
    Checked here rather than at parse time so cached verdicts go through it.
    """
    # Keyed over the roster, not over `entities`: a PERSON and a PLACE may legally
    # share a canonical_name (STU-506), and only the PERSON was adjudicated.
    by_name = {entity["canonical_name"]: entity for entity in persons}
    surfaces = {name: [name, *e.get("aliases", [])] for name, e in by_name.items()}

    def binds(merge: dict) -> bool:
        pair = {name: surfaces[name] for name in (merge["a"], merge["b"])}
        return _binds(merge["quote"], pair, lang_cfg) or _binding_passage(
            *pair.values(),
            [*snippets.get(merge["a"], []), *snippets.get(merge["b"], [])],
            lang_cfg,
        ) is not None

    merged_by_name: dict[str, dict] = {}
    for merge in sorted(merges, key=lambda m: not binds(m)):
        name_a, name_b = merge["a"], merge["b"]
        current_a = merged_by_name.get(name_a, by_name[name_a])
        current_b = merged_by_name.get(name_b, by_name[name_b])
        if current_a is current_b:
            continue
        title = next(
            (
                name for name in (name_a, name_b)
                if name in merged_by_name and _is_bare_title(by_name[name], lang_cfg)
            ),
            None,
        )
        if title:
            print(
                f"[alias-adjudication] skipping {name_a} = {name_b}: "
                f"the title {title} is already merged",
                file=sys.stderr,
            )
            continue
        if (name_a in merged_by_name or name_b in merged_by_name) and not binds(merge):
            print(
                f"[alias-adjudication] skipping {name_a} = {name_b}: "
                "one side is already merged and the quote does not bind the two",
                file=sys.stderr,
            )
            continue
        sides = {name: surfaces[name] for name in (name_a, name_b)}
        quote = merge["quote"]
        if not _binds(quote, sides, lang_cfg) and _coordinated(quote, sides, lang_cfg):
            print(
                f"[alias-adjudication] skipping {name_a} = {name_b}: "
                "the quote lists them as two people",
                file=sys.stderr,
            )
            continue
        unnamed = _unnamed_sides(quote, sides, lang_cfg, role_words)
        if unnamed:
            quote = _binding_passage(
                sides[name_a],
                sides[name_b],
                [*snippets.get(name_a, []), *snippets.get(name_b, [])],
                lang_cfg,
            )
        if quote is None:
            print(
                f"[alias-adjudication] skipping {name_a} = {name_b}: "
                f"quote does not name {', '.join(unnamed)}",
                file=sys.stderr,
            )
            continue
        attributive = [
            name for name in (name_a, name_b)
            if _attributive_only(
                sides[name],
                _mention_flanks(by_name[name], persons_full, chapters),
                lang_cfg,
            )
        ]
        if attributive:
            print(
                f"[alias-adjudication] skipping {name_a} = {name_b}: "
                f"{', '.join(attributive)} only ever modifies a noun, it is not a name",
                file=sys.stderr,
            )
            continue
        evidence = {
            "method": "context_adjudication",
            "confidence": "medium",
            "snippet": quote,
        }
        merged = _merge_entities(
            current_a, current_b, evidence, persons_full, role_words=role_words
        )
        earlier = [
            side["alias_resolution"] for side in (current_a, current_b)
            if any(side is entity for entity in merged_by_name.values())
        ]
        resolution = merged["alias_resolution"]
        resolution["evidence"] = [
            *(e for past in earlier for e in past["evidence"]), evidence,
        ]
        resolution["merged_from"] = [
            name for name in dict.fromkeys(
                [*(n for past in earlier for n in past["merged_from"]), *resolution["merged_from"]]
            )
            if name != merged["canonical_name"]
        ]
        folded = {
            name for name, entity in merged_by_name.items()
            if entity is current_a or entity is current_b
        }
        for name in folded | {name_a, name_b}:
            merged_by_name[name] = merged
        print(
            f"[alias-adjudication]   {name_a} = {name_b} "
            f"-> {merged['canonical_name']} ({merge['reason']})",
            file=sys.stderr,
        )

    roster = {id(entity) for entity in persons}
    resolved: list[dict] = []
    emitted: set[int] = set()
    for entity in entities:
        merged = merged_by_name.get(entity["canonical_name"]) if id(entity) in roster else None
        if merged is None:
            resolved.append(entity)
        elif id(merged) not in emitted:
            emitted.add(id(merged))
            resolved.append(merged)
    return resolved


def adjudicate_aliases(
    entities: list[dict],
    persons: list[dict],
    persons_full: dict,
    verdict_output: object | None,
    cache_path: Path,
    role_words: list[str],
    lang_cfg: dict,
    chapters: dict[str, str],
) -> list[dict]:
    """Merge contextually-evidenced alias pairs, from cache or the call stage's verdict.

    Never raises and never merges on a failure: a book whose verdict cannot be
    obtained keeps every entity separate, loudly.
    """
    if len(persons) < 2:
        return entities

    rows = judged_rows(persons, persons_full, lang_cfg, chapters)
    merges = load_cached_merges(cache_path, rows)
    if merges is None:
        if verdict_output is None:
            print(
                f"[alias-adjudication] WARNING: no verdict (call skipped or failed) — "
                f"merging nothing; "
                f"aliases among the {len(rows)} characters stay separate entities",
                file=sys.stderr,
            )
            return entities
        merges = parse_merge_verdict(verdict_output, rows)
        save_merge_cache(cache_path, rows, merges)

    print(
        f"[alias-adjudication] {len(merges)} merge(s) over a {len(rows)}-character roster",
        file=sys.stderr,
    )
    if not merges:
        return entities
    snippets = {row["name"]: row["snippets"] for row in rows}
    return _apply_merges(
        entities, persons, merges, persons_full, role_words, lang_cfg, snippets, chapters
    )


def main() -> None:
    payload = studio_io.read_payload()
    all_stage_outputs = payload.get("all_stage_outputs", {})
    previous_outputs = payload.get("previous_outputs", {})
    source = (
        all_stage_outputs.get("alias-resolution")
        or previous_outputs.get("alias-resolution")
        or payload.get("previous_stage_output")
        or {}
    )
    entities = source.get("entities", [])

    ctx = yaml.safe_load(payload.get("additional_context", "") or "") or {}
    lang_cfg = language_config(ctx)
    classification_cfg = ctx.get("classification", {}) or {}
    role_words = list(dict.fromkeys(
        list(classification_cfg.get("role_words", []))
        + [w.lower() for w in lang_cfg.get("person_cue_words", [])]
    ))

    verdict_output = all_stage_outputs.get(VERDICT_STAGE)
    if verdict_output is None:
        verdict_output = previous_outputs.get(VERDICT_STAGE)

    paths = studio_io.paths_from_payload(payload)
    mentions = load_mentions(paths.processing)
    entities = type_bare_titles(entities, lang_cfg)
    resolved = adjudicate_aliases(
        entities,
        judged_persons(entities, mentions, paths.processing, lang_cfg),
        persons_full=mentions,
        verdict_output=verdict_output,
        cache_path=paths.processing / "alias_adjudication.json",
        role_words=role_words,
        lang_cfg=lang_cfg,
        chapters=chapter_variants(paths.processing)[0],
    )

    json.dump({**source, "entities": resolved}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
