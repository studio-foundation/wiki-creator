# Wiki Creator

[![CI](https://github.com/studio-foundation/wiki-creator/actions/workflows/ci.yml/badge.svg)](https://github.com/studio-foundation/wiki-creator/actions/workflows/ci.yml)

**Powered by [Studio](https://github.com/studio-foundation/studio)** -- agentic pipeline orchestrator with structural validation.

> **Status: Active development.** This project is a work in progress and is not feature-complete. Expect rough edges and breaking changes.

Plenty of novels have readers but no wiki: building one by hand takes a community
months. Wiki Creator gives that community a first draft. Give it an EPUB, and it
finds the characters, places, organizations and their relationships, then writes
linked wiki pages with infoboxes, ready for Fandom or any MediaWiki.

![A generated page about Alice: a biography beside an infobox listing her family, allies and enemies](docs/images/alice-page.png)

*A page generated from* Alice's Adventures in Wonderland, *unedited.*

**[Quickstart](docs/quickstart.md)** (30 minutes, no API key) ·
**[Tutorial](docs/tutorial.md)** (each step explained) ·
**[Describing your book](docs/book-yaml.md)** (every setting)

Already-built wikis to browse: [Alice](public_domain/lewis_carroll/alice/output/01-alice_in_wonderland),
[Oz](public_domain/l_frank_baum/oz/output), and, in French,
[Boule de Suif](public_domain/guy_de_maupassant/boule-de-suif/output/01-boule-de-suif).

| Language | Reads books | Writes wikis |
| -- | -- | -- |
| English | ✅ | ✅ |
| French | ✅ | ✅ |
| Spanish | ✅ | ❌ |
| Yours | [add it](docs/adding-a-language.md), no code needed | |

Under the hood, it combines Python NLP (spaCy, GLiNER, coreference resolution)
with LLM agents run by Studio pipelines, which validate every output.

---

## How it works

The workflow is split into five Studio pipelines, each with structurally validated stages. Every stage declares the files it writes (`expected_outputs.files` in its contract), so a missing artifact fails the stage that owns it. Those declarations are globs that assume the `library/<author>/<series>/` layout, so a contract-checked book must live under `library/`; a throwaway bench or test corpus goes under `library/_bench/` (gitignored), which still matches the layout.

1. **wiki-extraction** -- Parses the EPUB, classifies front/back matter out of the narrative, extracts entities, clusters them, and splits by category (persons, places, organizations, factions, events).

2. **wiki-resolution** -- Summarizes each chapter, resolves entity clusters, extracts the inter-entity co-occurrence graph, merges aliases (lexical rules, then a contextual LLM adjudication pass), classifies entities using an LLM agent with a RALPH validation loop, and accumulates the series registry across tomes. Every stage up to the adjudication one is deterministic and offline.

3. **wiki-preparation** -- Discovers and types the relationships, fills the per-book infobox facts (status, affiliation, species), builds the character graph and the event layer, then batches everything into wiki input files.

4. **wiki-pages** -- Fans out over the planned page/section/relation calls, dispatching one `wiki-page-item` child run each (an engine `map` stage; per-item resume replays already-generated calls). Each child generates a page using an LLM agent inside a generation-validation group (max 3 iterations). A validator checks each page; rejected pages trigger a group retry with accumulated feedback. Validation includes anti-hallucination grounding against the source excerpts: proper nouns that never appear in the excerpts are rejected outright, and an optional LLM check (`validation.grounding.llm: true` in the book YAML, Ollama-backed) verifies that factual claims are supported by the excerpts.

5. **pages-export** -- Assembles the generated pages, runs a copyright check (no verbatim passages from the source), and exports to wikitext format.

A multi-tome series adds a sixth pipeline, **wiki-series**, run once after every tome: it merges each entity's per-tome pages into one series page (collapsed per tome), builds the series hub with a grounded arc paragraph, and publishes them to `library/<author>/<series>/output/_series/`.

## Getting started

New here? Follow the [quickstart](docs/quickstart.md). This section is the reference.

### Prerequisites

- Python 3.11+
- The [Studio CLI](https://github.com/studio-foundation/studio) **≥ 0.31.0**
  (batch map-stage dispatch + per-call token usage, STU-757; `${VAR}` in a
  map stage's `concurrency`, STU-2028):
  `curl -fsSL https://raw.githubusercontent.com/studio-foundation/studio/main/install.sh | sh`
  (GitHub Releases binary; `studio upgrade` updates an existing install — npm
  stopped at 0.29.0)
- Node.js 20 + npm — only for the `preview/` app (`npm ci && npm test` there);
  the pipeline itself needs no Node.js
- The spaCy models the books declare — installed by the `models` extra below
  (`en_core_web_lg`, `fr_core_news_lg`; ~1 GB). Skipping it does not fail the
  run: a missing model falls back to a smaller sibling of the same language and
  warns, so the book runs on a model it did not declare.
- [GLiNER](https://github.com/urchade/GLiNER) — only for books whose YAML sets
  `ner.invented_names: true`, i.e. novels whose proper nouns a stock model never
  memorized. There, GLiNER finds the entities by prompt and spaCy keeps doing the
  tokenizing, tagging and sentence splitting. Optional extra (pulls torch).

> **Language support:** page generation and validation follow the book's own
> language by default (`output_language` defaults to `book_language` — STU-607),
> so an English source yields an English wiki. Set a top-level `language:` key in
> your book YAML (e.g. `language: en`) to declare it, or override the output
> language alone with `generation.output_language`.

### Setup

```bash
git clone https://github.com/studio-foundation/wiki-creator.git
cd wiki-creator
pip install -e ".[models]"
# Optional, each pulls torch (large download):
pip install -e ".[gliner]"   # books with ner.invented_names: true
pip install -e ".[coref]"    # books with coref: true
cp .studio/config.example.yaml .studio/config.yaml
```

The editable install registers the `wiki` command (from `[project.scripts]`),
so `wiki ls` works from anywhere once the install completes. Use
`pip install -e ".[dev]"` instead to run the test suite — it carries
`en_core_web_sm`, the model the tests use, so `pytest -q` reproduces the
documented state without the ~1 GB `models` extra.

`defaults` in that file drives every LLM stage — no agent declares a model of
its own. It ships pointing at the provider the project's own runs use; the
example documents what swapping it costs.

### Run

Place a book YAML config in `library/<author>/<series>/books/` with the
corresponding EPUB. The `wiki` CLI is the front door — a thin launcher over
`studio run` with short book aliases, `--help`, and a `--dry-run` that prints
the command instead of running it. It owns no stage order (Studio does).

```bash
wiki ls                          # list books in the library
wiki book run narnia             # full pipeline (extraction through export)
wiki book run tog --max-chapters 3   # cap extraction to the first 3 chapters

# Single pipeline
wiki book extraction narnia
wiki book resolution narnia
wiki book preparation narnia

# Export / a slice of pages
wiki book pages narnia
wiki book pages narnia --entities "Lucy" "Peter" --force

wiki series run inheritance       # every tome in reading order, then the series wiki
wiki book add path/to.epub        # import an epub + scaffold a minimal YAML
wiki replay <run-id> --stage wiki-resolution   # restart from a boundary
wiki status [run-id]  ·  wiki logs <run-id>    # observability
```

A book resolves from a short query — its slug, series, author, or an explicit
`aliases:` list in the book YAML; an ambiguous query lists candidates.

The `Makefile` is the dev/test front door the CLI does not wrap. Each target
dispatches exactly one command; Studio owns all sequencing.

```bash
# Same full run as `wiki book run`, on an explicit book path
make run BOOK=library/c_w_lewis/narnia/books/01-the_lion_the_witch_and_the_wardrobe.yaml

# Run tests
pytest -q

# End-to-end smoke test — runs the EPUB parse + NER extraction stages on a
# small committed fixture novella, no real book or LLM required
make smoke

# Golden regression — chains the deterministic resolution stages on the same
# fixture and diffs every stage output against committed goldens
make golden
```

## Project structure

```
wiki-creator/
├── .studio/              # Studio configs (pipelines, agents, contracts, tools)
├── library/              # Book configs (.yaml) and EPUBs, per author/series
├── wiki_creator/         # Python package (NER, clustering, export logic)
├── scripts/              # Pipeline stage scripts (called by Studio)
├── tests/                # Test suite (pytest)
└── Makefile              # Developer commands
```

## Contributing

Contributions are welcome — see [CONTRIBUTING.md](./CONTRIBUTING.md). The two
that grow the tool toward new communities have their own guides:

- **[Adding a language](docs/adding-a-language.md)** — a `cue_words/<lang>.json`
  lang pack so the pipeline runs on books in your language.
- **[Adding or adapting a page template](docs/adding-a-template.md)** — infobox
  slots, sections, tiers and localized labels in `wiki_creator/templates/`.

All participants are held to the [Code of Conduct](./CODE_OF_CONDUCT.md).

## License

GNU Affero General Public License v3.0 or later (AGPL-3.0-or-later) -- see [LICENSE](./LICENSE).

Copyleft by conviction, matching [Studio](https://github.com/studio-foundation/studio): anyone may use, study, and modify Wiki Creator, but modified versions -- including those offered as a network service -- must share their source under the same terms. The AGPL applies to the *program*; the wiki pages it generates are your output, not covered by this license.

### Models are dependencies, not distribution

Wiki Creator ships **no model weights**. Every model it uses is a dependency you install or download yourself, so no third-party model license reaches the AGPL distribution:

- **spaCy models** are pulled by the `models`/`dev` extras from Explosion's own release wheels, each under its own license: `en_core_web_lg`/`sm` are **MIT**, while `fr_core_news_lg` is **LGPL-LR** (its UD French Sequoia training data is LGPL-LR). LGPL-LR is weak copyleft: it constrains *your* redistribution of that model, not this program. Check a model's `meta.json` for its terms before you redistribute it.
- **GLiNER** and its NER model (`ner.invented_names: true` books) are downloaded from Hugging Face at runtime; the coreference and embedding extras behave the same way.

The tool never bundles a community or in-house model, so the GPL chain a bundled community model would create does not apply here. If you install a copyleft-licensed model yourself, that license governs *your* use of that model, independently of this program's AGPL.
