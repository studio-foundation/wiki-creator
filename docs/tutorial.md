# Tutorial: how the novella becomes a wiki

The [quickstart](quickstart.md) ran everything at once. This runs the same book
one pipeline at a time and opens what each one wrote. Do the quickstart's steps 1
and 2 first.

The novella is *The Salt Guild Ledger*, four one-paragraph chapters: Mira Vale and
Captain Elias Thorn have their cargo confiscated in Port Saffron, and steal it
back. Its config is
[`01-salt_guild_ledger.yaml`](../public_domain/wiki_creator/salt_guild_ledger/books/01-salt_guild_ledger.yaml).

Everything lands beside the book. Two shortcuts for the commands below:

```bash
BOOK=public_domain/wiki_creator/salt_guild_ledger
WORK=$BOOK/processing_output/01-salt_guild_ledger
```

## 1. Extraction: who is in this book?

```bash
wiki book extraction novella
```

| Stage | What it does | Writes |
| -- | -- | -- |
| `epub-parse` | Turns the EPUB into clean text, split into chapters. | `epub_data.json` |
| `section-filter` | Asks the model which sections are not story (copyright page, table of contents). | `section_filter.json` |
| `entity-extraction` | Finds names, and where each one appears. | `chapters.json`, `persons_full.json`, `places_full.json`, `orgs_full.json`, `events_full.json`, `factions_full.json` |
| `entity-clustering` | Groups the spellings of one name. | |
| `split-clusters` | Sorts the groups by type. | `splits.json` |

Only `section-filter` uses the model. Look at the people found:

```bash
python -c "import json; print(*(e['raw_mentions'] for e in json.load(open('$WORK/persons_full.json'))['persons_full'].values()), sep='\n')"
```

Two things to notice, because your own book will have them too:

- **The Heron is listed as a person.** It is a ship. Step 2 removes it.
- **The Salt Guild is nowhere.** The small language model did not see a name in
  it. The large models find more, and
  [`ner.invented_names`](book-yaml.md#finding-names) more again in fantasy.

## 2. Resolution: which names are the same person?

```bash
wiki book resolution novella
```

| Stage | What it does | Writes |
| -- | -- | -- |
| `chapter-summary` | Summarizes each chapter in bullet points. | `chapter_summaries.json` |
| `resolve-clusters` | Gives each group one name. | |
| `relationship-extraction` | Counts who appears near whom. | `relationships.json` |
| `alias-resolution` | Merges aliases the wording proves. | |
| `alias-adjudication` | Asks the model about the aliases that need context. | `alias_adjudication.json` |
| `entity-classification` | Settles each entity's type and importance. | `entities_classified.json` |
| `write-registry` | Records the final cast, shared by every book of a series. | `registry.json` |

```bash
python -c "import json; [print(e['canonical_name'], e['type'], e['importance'], e['aliases']) for e in json.load(open('$WORK/entities_classified.json'))['entities']]"
```

```text
Mira Vale PERSON principal ['Mira Vale']
Heron OTHER ignored ['Heron']
Port Saffron PLACE secondary ['Port Saffron']
Captain Elias Thorn PERSON principal ['Captain Elias Thorn', 'Elias Thorn']
```

- "Captain Elias Thorn" and "Elias Thorn" are one character.
- The Heron is ignored, because the config says so under `entity_overrides`. This
  is how you correct the pipeline: state a fact about your book.
- *Principal*, *secondary* and *figurant* (a walk-on part) decide how long a page
  gets. The config's `notability` block set the bar.

**Try it:** delete the `entity_overrides` block and run this pipeline again. The
Heron comes back as a character. Put the block back before going on.

## 3. Preparation: what do we know about them?

```bash
wiki book preparation novella
```

| Stage | What it does | Writes |
| -- | -- | -- |
| `entity-status` | Alive or dead at the end of the book? | `entity_status.json` |
| `entity-affiliation` | Which group do they belong to? | `entity_affiliation.json` |
| `entity-species` | Which species? Only for books with invented names, so skipped here. | |
| `discover-relationships` | Reads the text for ties: ally, enemy, family. | `relationships_discovered.json` |
| `relation-reconciliation` | Looks again at characters left with no tie. | updates the same file |
| `classify-relationships` | Types and describes each tie. | `relationships_classified.json` |
| `build-character-graph` | Adds this book to the series' graph. | `character_graph_delta.json` |
| `build-event-layer` | Turns chapter summaries into dated, ranked events. | `events.json` |
| `wiki-preparation` | Packs what is known about each entity for the writer. | `wiki_inputs/.../batch_*.json` |

```bash
cat $WORK/entity_status.json
```

A status must come with a sentence quoted word for word from the book, naming the
character. Without one it stays `unknown`. The same rule applies to affiliation:
an empty box is better than an invented fact.

## 4. Export: write the pages

```bash
wiki book pages novella
```

| Stage | What it does | Writes |
| -- | -- | -- |
| `generate-wiki-pages` | Writes each page section by section, from excerpts of the book. | `wiki_pages.json` |
| `generate-book-synopsis` | Writes the plot page. | `book_synopsis.json` |
| `generate-event-pages` | Writes a page per major event, when there is one. | `event_pages.json` |
| `consolidate-editorial-stance` | Reports pages that break the chosen point of view. | `editorial_stance_report.json` |
| `wiki-generation` | Assembles the final set of pages. | |
| `copyright-check` | Stops the export if a page copies the book word for word. Only warns on a public domain book. | |
| `wiki-export` | Converts everything to wikitext. | `output/01-salt_guild_ledger/` |

This is where most of the model calls go. Main characters' pages are checked
against the excerpts they were written from, and rewritten if they name someone
the excerpts do not.

```bash
cat $BOOK/output/01-salt_guild_ledger/characters/Mira_Vale.wiki
wiki preview novella
```

Not happy with one page? Rewrite just that one:

```bash
wiki book pages novella --entities "Mira Vale" --force
```

## Where to go from here

- `wiki status` lists your runs, and `wiki logs <run-id>` shows one in detail.
- `wiki replay <run-id> --stage wiki-preparation` restarts a run partway.
- `wiki cache clean novella --all` erases everything built for the book.
- `wiki series run <series>` builds every book of a series, then one combined
  wiki.
- [Describing your book](book-yaml.md) lists every setting.
