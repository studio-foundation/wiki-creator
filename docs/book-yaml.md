# Describing your book

Each book has a YAML file beside its EPUB, with the same name:

```text
library/<author>/<series>/books/01-my_book.epub
library/<author>/<series>/books/01-my_book.yaml
```

`wiki book add my-book.epub` writes a starter. Keep both files at that depth:
elsewhere, the pipeline does not recognize its own output. The number in front
gives the reading order within a series.

You need to know the novel, not the code. Only the first two keys below are
needed, and a good first run often takes nothing more.

```yaml
file_path: library/jane_doe/my_book/books/01-my_book.epub
spacy_model: en_core_web_lg
```

The [novella's config](../public_domain/wiki_creator/salt_guild_ledger/books/01-salt_guild_ledger.yaml)
is the shortest working example.

## The basics

| Key | Default | Meaning |
| -- | -- | -- |
| `file_path` | required | Path of the EPUB, from the root of the repository. |
| `spacy_model` | required | The model that reads the book's language: `en_core_web_lg` (English), `fr_core_news_lg` (French). Without it, the book is taken for French. |
| `language` | from `spacy_model` | `en`, `fr` or `es`. Needed only with a model whose name does not start with the language. |
| `aliases` | none | Short names for the command line: `[tog]` lets you type `wiki book run tog`. |
| `novel_summary` | none | A few sentences of plot, given to the model when it describes relationships. |
| `coref` | `false` | Follow "he" and "she" back to the character. More complete, slower, and needs `pip install -e ".[coref]"`. |
| `workers` | `1` | How many chapters `coref` processes at once. Four need about 10 GB of memory. |
| `public_domain` | by folder | Whether the book is free of rights. If so, pages quoting it word for word get a warning instead of blocking the export. Books under `public_domain/` already are. |

## Finding names

| Key | Default | Meaning |
| -- | -- | -- |
| `ner.invented_names` | `false` | Are the names made up (Ra'zac, Celaena) rather than ordinary (Peter, Lucy)? Needs `pip install -e ".[gliner]"`. Also turns on the species box. |
| `ner.character_names` | none | Characters called by a common noun: `[Hatter, White Rabbit]`. |
| `ner.threshold` | `0.5` | With invented names: lower finds more names, and more mistakes. |
| `min_mentions_absolute` | `3` | Names appearing less often than this are dropped. |
| `parsing.chapter_marks` | none | If chapters are not found: the exact lines the book prints to open each one. |

## Who is who

| Key | Default | Meaning |
| -- | -- | -- |
| `classification.role_words` | by language | Words for a role, not a person: `[assassin, captain]`. |
| `classification.role_patterns` | by language | The same, as regular expressions. |
| `classification.roles_naming_one_character` | none | Roles this book uses for exactly one person: `[crown prince]`. |
| `classification.concept_keywords` | none | Ideas that look like names but are neither a character nor a place: `[magic, wyrdmark]`. |
| `classification.relationship_types` | none | Bonds special to this world, each with a `name` and a `description` saying when it applies. |
| `use_llm`, `llm_model` | `false`, `mistral` | Ask a local Ollama model to confirm aliases built on a title. |

`entity_overrides` corrects one entity, by name:

```yaml
entity_overrides:
  Carvahall:
    force_type: PLACE      # PERSON, PLACE, ORG, EVENT, FACTION or OTHER
  Heron:
    exclude: true          # no page
  Strider:
    merge_into: Aragorn    # the same person
```

It only applies to names the pipeline found: it cannot add one.

## How important is each character?

Importance sets the length of a page: `principal`, `secondary`, or `figurant` (a
walk-on part). By default it is relative to the book: the top 10% by mentions are
principal, and the top 40% at least secondary.

```yaml
notability:
  strategy: absolute       # fixed counts instead; use this for a series
  fallback_absolute: { principal: 41, secondary: 9, figurant: 3 }
  per_type:
    PLACE: { principal: 48, secondary: 16, figurant: 3 }
    PERSON:
      principal: { min_mentions: 50, min_chapters: 15 }   # both are required
```

## How pages read

All under `generation:`.

| Key | Default | Meaning |
| -- | -- | -- |
| `output_language` | the book's | Language of the wiki: `en` or `fr`. |
| `register` | neutral | The tone, in your words: `Whimsical, in the voice of a Victorian tale.` |
| `validate_pages` | `principal` | Which pages are checked against the book: `principal`, `secondary` (and above), `all`, `off`. |
| `chapter_summary.mode` | `extractive` | `llm` gives better summaries, and so better events, for one model call per chapter. |
| `chapter_summary.max_bullets` | `8` | Points per chapter. |
| `chapter_summary_max_chapters_per_entity` | `8` | How many chapters feed one page. |
| `narrative_arc.weights` | `[0.25, 0.5, 0.25]` | Share of setup, rising action and resolution in a character's story. |
| `narrative_arc.acts` | none | Instead of weights, the chapters of each: `{setup: [1, 3], rising: [4, 22], resolution: [23, 25]}`. |
| `narrative_arc.max_events` | `18` | How many events a character's story holds. |
| `editorial_stance.mode` | `hybrid` | `in_universe` writes as if the world were real, `out_of_universe` as about a novel. |
| `editorial_stance.forbid_author_mentions` | `true` | Keep the real author out of the pages. |

What each tier of page holds, and how long it may run:

```yaml
generation:
  principal:
    sections: [infobox, biography, narrative_role, personality, physical, relationships, trivia, references]
    sections_by_type:
      PLACE: [infobox, biography, physical, events, references]
    max_tokens_per_page: 2000
  figurant:
    sections: [infobox, biography]
    max_tokens_per_page: 200
```

A type missing from `sections_by_type` uses `sections`. To go further, see
[adapting a page template](adding-a-template.md).

## Keeping spoilers and mistakes out

| Key | Default | Meaning |
| -- | -- | -- |
| `validation.forbidden_names` | none | Names that must never appear. If book 1 hides that its heroine is a lost princess, list the princess here. |
| `validation.grounding.llm` | `false` | Have an Ollama model check every claim as well. Slow. |
| `export.red_links` | none | Links to missing pages that you want kept. |

## Names on the wiki

| Key | Default | Meaning |
| -- | -- | -- |
| `export.categories.labels` | by language | Category names: `persons`, `principal`, `secondary`, `locations`, `organizations`, `events`. |
| `export.index.principals_shown`, `.places_shown` | `8`, `5` | How many the home page lists. |

## Other keys

Some shipped configs contain keys missing from this page. `description`,
`validation.series` and `validation.forbidden_series` have no effect today.

## After a change

Run the book again. If a page does not follow, its old answer was reused:
`wiki cache clean <book>` forgets the model's answers, and `--all` starts over.
