# Lang packs (`cue_words/<lang>.json`)

A **lang pack** is the per-language detection vocabulary the deterministic
pipeline runs on. One JSON file per language lives in
`wiki_creator/cue_words/` — `en.json`, `fr.json`, … — keyed by the language
code returned by `book_language()` (the book YAML `language:` key, else
inferred from `spacy_model`, else `fr`).

Everything language-specific in extraction, classification, resolution, POV
detection and the editorial-stance pass reads from here. **No vocabulary lives
in Python** (see `CLAUDE.md`): a script that needs words looks them up in the
pack and degrades to an empty collection if an *optional* key is absent.

## Loading and validation

`wiki_creator.lang.load_lang_config(language, *, allow_en_fallback=False)`
loads and validates the pack. It **fails loudly** — raising `LangPackError`
with an actionable message — when:

- the file `cue_words/<language>.json` does not exist,
- it is not readable JSON / not a JSON object,
- a **required** key (below) is missing.

There is **no implicit English fallback**. A book in an unsupported language
stops the run instead of being silently processed with English cue-words
(which would corrupt POV, type retagging, apposition and alias detection with
no error). The English fallback still exists but is **opt-in per call**: pass
`allow_en_fallback=True` to deliberately process a book with `en.json`.

## Adding a language

1. Copy `cue_words/en.json` to `cue_words/<code>.json` (e.g. `es.json`).
2. Translate/adapt every **required** key below to the target language. Keep
   the values lowercased, matching the existing packs.
3. Fill the **optional** keys your language needs (skip the rest — they default
   to empty).
4. Set `language: <code>` in the book YAML (or use a matching `spacy_model`).
5. Run `pytest tests/test_lang.py` — validation runs on load, so a missing key
   surfaces immediately.

You should not need to read pipeline code: the tables below say what each list
feeds. All values are plain JSON lists **except** `editorial_stance_markers`,
which is an object of three lists, and `head_noun_types`, an object of lists
keyed by entity type.

## Required keys

Present in every pack; a missing one is a hard error at load time.

| Key | Feeds | Role |
| --- | --- | --- |
| `place_cue_words` | extraction | Common nouns that hint a token names a place (`city`, `castle`). |
| `person_cue_words` | extraction, clustering, alias resolution | Titles/honorifics that hint a person (`king`, `sir`, `lady`). |
| `place_prepositions` | extraction | Prepositions preceding a location (`in`, `at`, `from`). |
| `event_suffixes` | extraction | Trailing nouns marking a named event (`ball`, `festival`, `eve`). |
| `pronouns` | POV, coref, relationship extraction, chapter summary | Full pronoun set of the language; excluded from entity names, used for coref. |
| `determiners` | chapter summary, alias resolution | Articles/demonstratives (`the`, `a`, `this`) stripped from name spans. |
| `noise_words` | chapter summary, cluster resolution | Filler words that must never survive as an entity name. |
| `coordination_connectors` | extraction | Words joining coordinated names (`and`, `&`) so they split correctly. |
| `reveal_words` | alias resolution | Phrases signalling a name reveal (`true name`, `alias`). |
| `geo_keywords` | classification | Geography nouns that push a PLACE toward the geographic sense. |
| `event_keywords` | classification | Nouns that classify an entity as an EVENT (`ceremony`, `feast`). |
| `action_cues` | event layer, chapter summary | Verbs that mark a narrative action, seeding event detection. |
| `geo_suffixes` | classification | Toponym suffixes (`mountains`, `river`, `isle`). |
| `role_words` | classification, facts, preparation, chapter summary, alias resolution | Role nouns (`captain`, `champion`) used for role facts and titles. |
| `role_patterns` | classification | Regexes capturing role phrases (`king's champion`). |
| `flashback_cues` | chapter summary | Phrases marking a flashback, setting `temporal_context`. |
| `first_person_pronouns` | POV (`parse_epub`) | First-person pronouns used to detect first-person narration. |
| `third_person_thought_markers` | POV, chapter summary | Phrases (`he thought`) marking third-person interiority. |
| `name_connectors` | grounding, clustering, alias resolution | Particles inside multi-word names (`of`, `de`, `van`). |
| `editorial_stance_markers` | consolidation (STU-508) | Object with `meta_narrative` / `reader_address` / `author` lists driving the editorial-stance drift pass. |

## Optional keys

A pack may omit these; the consumer degrades to an empty collection.

| Key | Feeds | Role |
| --- | --- | --- |
| `false_positive_words` | extraction, chapter summary | Words wrongly captured as entities in this language (empty for English). |
| `first_person_prefixes` | POV (`parse_epub`) | Elided first-person prefixes (French `j'`, `m'`); empty for English. |
| `elision_prefixes` | grounding | Elision prefixes stripped when matching names (French `l'`, `d'`); empty for English. |
| `first_person_artifact_tails` | extraction | Verb tails that flag a false "I …" entity artifact; language-specific. |
| `language_id_markers` | wiki page validator | Copula phrases (`is the`, `was a`) used to sanity-check generated prose language. |
| `placeholder_markers` | page generation | Prompt-placeholder phrases (`si connu`, `if known`) that flag a leaked template when echoed into a page. |
| `self_introductions` | alias adjudication (STU-2009) | First-person self-introduction phrases (`i'm`, `je m'appelle`): a merge quote introducing one side under a name binds its unnamed speaker. Absent → every merge quote must name both sides. |
| `pipeline_metric_terms` | editorial consolidation | Metric nouns (`cooccurrence`, `mentions communes`) that flag a leaked pipeline count when a raw number sits next to them (STU-579). Absent → the metric scan finds nothing. |
| `title_prefixes` | clustering | Leading honorifics/particles/articles stripped before name comparison (`m.`, `monsieur`, `don`, `le`). Unioned with `person_cue_words` (which also carries strippable titles like `king`). Absent → only `person_cue_words` is stripped. |
| `masculine_titles` | clustering | Gendered honorifics marking a masculine title (`m.`, `monsieur`, Spanish `don`/`señor`) — used to block a masculine/feminine merge. No hardcoded default; each pack declares its own. |
| `feminine_titles` | clustering | Gendered honorifics marking a feminine title (`mme`, `madame`, Spanish `doña`/`señora`). Counterpart of `masculine_titles`. |
| `masculine_ranks` | clustering | Gendered titles of rank (`king`, `lord`). Block a merge like `masculine_titles`, but introduce no couple: "the King and Queen Lucy" are not a Mr. and Mrs. Lucy. |
| `feminine_ranks` | clustering, person facts | Counterpart of `masculine_ranks` (`queen`, `lady`). Also holds an unmarried woman's title (`mlle`, `miss`, `señorita`): "M. et Mlle Dufour" are not spouses. Person facts read it as female gender evidence. |
| `geographic_keywords` | verify-entity-types | Place-type nouns (`rue`, `église`, Spanish `calle`/`plaza`) that mark a name as obviously geographic, skipping the LLM type check. Absent → the check never short-circuits. |
| `demonyms` | extraction | Masculine singular demonyms (`prussien`, `français`); a capitalized one (or its `-s` plural) on a non-PERSON span is retyped FACTION (STU-787). For a model with no NORP label (French); absent → no retype. |
| `speech_verbs` | extraction | Dialogue-tag verbs (`said`, `reprit`); one next to a name typed ORG/PLACE scores it as a person in the context retag. Absent → no speech-verb signal. |
| `speech_verb_positions` | extraction | Where a `speech_verbs` verb sits relative to the name: `after` (`Cain said`), `before` (`dit Gringoire`, an optional `determiners` article between: `reprit la Gaultière`), or both — French dialogue tags invert. Absent → the verbs are never read. |
| `possessive_suffixes` | extraction | The possessive glued to a name (`'s`, `’s`); one after a name typed ORG/PLACE scores it as a person in the context retag. Absent → no possessive signal (French and Spanish mark possession with a preposition). |
| `head_noun_types` | classification (STU-2303) | Object `{TYPE: [nouns]}`: a name whose head noun (the word before the first `name_connectors` particle, else the last word) is listed takes that type. `EVENT` (`battle`) always wins on a name of two words or more; `ORG`/`FACTION` (`council`, `clan`) retype a PERSON or OTHER; `OTHER` (`crown`) demotes a PERSON of two words or more. Absent → no retype. |

## The required/optional split

Required = the keys populated in **both** shipped packs (`en.json`, `fr.json`),
i.e. the vocabulary a working language genuinely needs. Optional = keys that are
empty or absent in at least one shipped pack because the language doesn't need
them or the list is advisory. `REQUIRED_KEYS` and `OPTIONAL_KEYS` in
`wiki_creator/lang.py` are the source of truth; the tables above mirror them.
