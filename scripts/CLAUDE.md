# CLAUDE.md — scripts/

Pipeline stage behavior. Moved verbatim from the root CLAUDE.md Gotchas section so it loads only when working under `scripts/`.

## Gotchas

- Pattern alias merging is gone (STU-538): `alias_pattern_templates` and
  `_detect_pattern_match` are deleted, not fixed. The templates named only `{b}`
  (`\byou may call me {b}\b`), so a hit was a property of **one** entity's context
  and merged it with whatever entity happened to be paired first — Solembum the
  werecat says "you may call me Solembum" *to* Eragon, and NER pools both entities'
  snippets, so Eragon absorbed him at `confidence: high`. The measurement is the
  whole argument: over the 6 books with cached extraction the templates fired **340
  times, with 0 true positives** (Solembum matched all 70 PERSONs of Eragon,
  including `Christopher Paolini` off the copyright page; Hoid swallowed Way of
  Kings). Anchoring `{a}` was tried first and is not enough — it cuts 340 to 1, and
  that 1 is still false (`"queen, and her own people called her queen lucy"`), because
  `{a}[^.]{0,80}` buys adjacency, not apposition: *"Eragon looked at the man known as
  Solembum"* still matches. **Every real hit in the library has `{b}` = the speaker
  naming themselves**, which is no alias at all; the shape only pays when the speaker
  is already known by another name (`"Wit will suffice—or if you must, you may call
  me Hoid"`), and that needs dialogue attribution, not a regex. The two paths that
  do find aliases (`_detect_title_alias`/`_detect_pure_title_in_context`, and
  reveal-words → LLM) are untouched. **This costs no recall**: the phrases nobody
  says in these books were never found — Throne of Glass's Celaena/Lillian is real
  and was never merged by pattern (its evidence is 2nd-person address, `"your name is
  Lillian Gordaina"`, and pronouns), and no signal even proposes that pair today
  (`role_symmetric` needs `_names_share_token`, `reveal_words` are absent, embeddings
  were falsified in STU-468). Finding it is contextual adjudication, a separate
  ticket. The golden diff is one always-zero counter; no entity moved.
  `detect_named_aliases` has no production caller — it lost its pattern strategy here
  but is dead API either way (deleted in STU-539).


- An honorific is not a role (STU-541): `_detect_title_alias` merged **Mr Beaver and
  Mrs Beaver into one Narnia entity**. The rule is written for `Captain Westfall` →
  `Chaol Westfall`, where the role designates one person, so the remainder
  (`westfall`) discriminates. `mr`/`mrs`/`miss` reach `role_words` through
  `person_cue_words` like any other title, and a married couple differs **only** by
  the honorific — the surname is the very part that cannot tell the spouses apart, so
  a matching remainder identifies nobody. A merge is refused when both entities bear
  titles that never overlap. **Titles are compared per entity, not per name**: once
  bare `Beaver` has absorbed `Mr Beaver`, it *is* Mr Beaver, and a per-name check
  would let it match `Mrs Beaver` and remarry the couple transitively. The remainder
  matches **whole tokens** (`_contains_token_run`), never a substring — `Beavers` is
  the couple, and `beaver` sitting inside it is an accident of spelling. What still
  merges and must keep merging: `Mr Tumnus` → `Tumnus` (one side titled, no conflict),
  `Captain Westfall` → `Chaol Westfall`.


- STU-541's rule lived only in `alias-resolution`; `entity-clustering` remarried the
  Beavers one stage upstream (STU-585). The clustering matcher already refuses a union
  when both names bear **conflicting gender titles** (`has_conflicting_gender_title`,
  the M./Mme Vidal machinery), and `split_conflicting_first_names` splits a cluster
  that a bare surname bridged transitively — the honorific-per-entity rule STU-541
  describes, already in place. It failed on English only because the vocabulary was
  misaligned: `person_cue_words` carries **bare** `mr`/`mrs`/`miss` (so `Mr Beaver`
  strips to `beaver` and clusters with `Beaver` — needed for `Mr Tumnus` → `Tumnus`),
  but `masculine_titles`/`feminine_titles` held only the period forms `mr.`/`mrs.`, so
  the extracted bare `mr`/`mrs` matched no gender set and the conflict was invisible.
  Fix is data, not code: `en.json` gender sets now carry the bare forms beside the
  period ones. **The apparent `mr.`/`mr` duplication is load-bearing** — the gender set
  must match the token `extract_leading_titles` yields, which is the bare honorific
  `person_cue_words` strips; drop the bare form and the Beavers remarry. Adding
  `mr`/`mrs` to `title_prefixes` would instead make `Mr Beaver` and `Mrs Beaver`
  *identical* after stripping — the merge, not the fix. French was already aligned
  (`mme`, `madame` in both `person_cue_words` and `feminine_titles`), which is why the
  bug was English-only. `make golden` unchanged (fixture novella has no Mr/Mrs).
  Ranks (`king`/`queen`) live in their own `masculine_ranks`/`feminine_ranks` keys
  (STU-2271): they refuse the merge too, but the couple reading of "M. et Mme
  Loiseau" must not see them, since "the King and Queen Lucy" names one queen.
  Two ranks of one gender over a land ("King of Ev" / "Prince of Ev") stay apart
  too (STU-2279); "M. de X" is no rank, since M. de X can be the count of X.
  An unmarried woman's title (`mlle`, `miss`, `señorita`) is a rank too
  (STU-2278/2283): "Mr. and Miss Dufour" are no couple. `person_facts` reads
  `feminine_ranks` as female gender words, so a moved title still states a gender.
- In a split a shared surname forces, a one-token name joins only the group whose
  first names carry it; a name matching no group, or several, stays alone, and only
  the bare surname still goes to the largest group (STU-2317). The groups a split
  leaves go back through it, so a second surname conflict splits too. Before this,
  every bare name went to the largest group: on *Cien años de soledad* Úrsula,
  Amaranta, Arcadio and José became one `Aureliano Buendia` of 1300 mentions, and
  the two "le Second" twins one person.
- **A clustering change is measured on a real book without any LLM call.** Load
  `entities_for_resolution` from the book's `processing_output/<slug>/extraction_cache.json`
  and call `entity_clustering.build_clusters(ents, **_book_inputs(<book yaml>))`, once
  on `main` and once on the branch: seconds, deterministic, and the before/after
  cluster list is the PR's proof.


- A species is not a role (STU-559): `pure_title` merged **the Shade into a sword
  and the Urgals into a mountain** on Eragon. Its premise — a bare role name
  designates a named character — is true only of a role exactly one character
  wears, and it read that off `role_words`, where `01_eragon.yaml` declares
  `rider`, `elf`, `urgal`, `shade` beside `king` and `queen`. So the book YAML
  now declares the property directly: `classification.roles_naming_one_character`
  lists the roles **this novel** uses, bare, as a name for one character — the
  "Config Is Read By People Who Know Books" rule, since a reader of Eragon knows
  without hesitation that `king` designates a man and `urgal` a species. An
  undeclared book merges nothing here (STU-539's asymmetry: a false merge invents
  a character and deletes a real one; a false negative leaves two pages that are
  each still correct), so only `throne-of-glass` declares it — `crown prince` and
  `captain`, its two measured true positives. `_detect_pure_title_in_context` no
  longer takes `role_words` **at all**: the two vocabularies being confusable is
  the defect, so the parameter is gone rather than filtered. That also drops
  STU-471's head-noun inference from this path — a declared phrase is matched
  whole (`_is_pure_title` keeps it, for `_pick_canonical_name`).
  **The config gate is not enough, and the second cause is separately measured.**
  `_is_apposition` took a comma for apposition: between `Zar'roc` and `Shade` in
  *"As for Zar'roc, the Shade might have it"* sit only `,` and `the`, so
  adjacency was declared apposition — the STU-536/STU-538 shape one layer down.
  A reader would plausibly declare `shade` (the Shade *is* Durza), which brings
  the sword merge straight back, so `_tokens_between_are_connective` now refuses
  **a comma plus a determiner**: apposition renames without re-determining
  (`Dorian Havilliard, Crown Prince of Adarlan`), while a comma followed by a
  fresh determined noun phrase opens a phrase that heads its own clause (`the
  Shade might have`, `the Urgals ceased`). **The comma is the gate, not the
  determiner** — `Brullo — the Master —` is the appositive dash form STU-281 was
  built for and keeps merging. Measured by replaying the deterministic chain on
  full rosters (ToG 60 ch, Eragon 67 ch, Narnia 20 ch — the 5-chapter caches
  answer a different question, per STU-539): **5 fires / 2 true → 2 fires / 2
  true**, both true positives kept. `alias-adjudication` is not a substitute: it
  runs *after* this stage (so a false merge is already baked into the roster it
  reads) and returned `merge: null` on every cached book.
  **`Queen` → `Lucy` is not the true positive STU-559 recorded**, which is why
  Narnia declares nothing: the novel writes `Queen Lucy` 5 times and `Queen
  Susan` 4, so bare `Queen` names neither sister and the merge steals Susan's
  mentions — STU-541's Mr/Mrs Beaver, reached through the other detector. The
  question `roles_naming_one_character` asks is "does this word, bare, name one
  character in **this** novel", not "is it a title": `king` is a title in ToG and
  still names nobody there (Adarlan's king and Brannon both wear it), which is
  why splitting `role_words` into titles-vs-species — the shape the ticket
  proposed — would have kept `King` → `Brannon`.

- `roles_naming_one_character` also seeds an entity, not just a merge (STU-778):
  every mechanism above (`is_bare_role`, `_detect_pure_title_in_context`,
  `_leading_role`) presupposes a candidate PERSON already exists to strip or
  merge — none of them can conjure one from nothing. Peter Rabbit's father is
  never given a proper name at all: `"your Father had an accident there; he was
  put in a pie by Mrs. McGregor"` is his only mention in the whole book, so no
  span downstream of `doc.ents` ever has anything to work with. `entity_extraction.py`
  now attaches a **second** `BookGazetteer` (`wiki_creator/nlp/gazetteer.py`,
  `case_sensitive=False`/`LOWER` — a role word is book-declared lowercase but a
  book capitalizes it as address, `"Father"`) keyed off the same
  `classification.roles_naming_one_character` list `alias-resolution` already
  reads, so a reader declaring a role there gets both behaviors — merge into a
  proper name if one is found nearby, or stand alone as its own entity if none
  ever is — from one config line, not two.
  **`_is_valid_mention`'s uppercase-first-letter rule is the recall boundary, on
  purpose.** Matching case-insensitively catches "Father"/"father"/"FATHER" as
  *candidate* spans, but the extractor's existing validity gate (same one every
  other PERSON span passes through) only keeps the capitalized ones — a bare
  lowercase "his father" stays the common noun, never a page. This mirrors why
  the declared-name gazetteer is case-sensitive at all: a role word only
  functions as a name-substitute when the book capitalizes it that way. A book
  whose role word is never capitalized synthesizes nothing — a real, known gap
  (no book in the corpus needs it today), left rather than solved, per STU-538's
  "measure before adding a heuristic" norm.
  **Exempt from `min_mentions_absolute`, not double-gated on it.**
  `filter_entities_by_min_mentions` takes the same role-word set and keeps a
  matching entity regardless of mention count — the floor exists to cut noise on
  an *ordinarily*-mentioned character, and a role the editor already declared as
  naming one character has already cleared a stricter bar than a frequency
  count. Peter Rabbit's `Father` has exactly one mention against
  `min_mentions_absolute: 2`.
  **Two gazetteer pipes need two names.** spaCy's `Language.factory` component
  name collides on a second `add_pipe("book_gazetteer", ...)` call with the same
  default name, so `attach()` takes a `pipe_name` — the declared-name gazetteer
  keeps `book_gazetteer` (byte-identical for every existing caller), the
  role-seed one is `role_seed_gazetteer`. `is_bare_role`/
  `_detect_pure_title_in_context` are unchanged: they still only ever *decide
  what to do with* a candidate, seeded or not.


- Contextual alias adjudication (STU-539): the alias pair no rule proposes is
  decided by one LLM verdict per book, over the **whole PERSON roster** — the
  `section-filter` shape (STU-529), with the opposite bias: every failure path
  (missing verdict, timeout, unparseable verdict, hallucinated name) **merges
  nothing** and warns, because STU-538's asymmetry runs the other way from
  STU-529's. A false merge invents a character, deletes a real one, and
  `Registry.accumulate` carries it into every later tome; a false negative leaves two
  pages that are each still correct. Since STU-589 the call is a **pre/call/post
  split** inside `wiki-resolution`, not a subprocess: `alias_adjudication_pre.py`
  builds the roster and decides cache hit/miss (`needs_verdict`), a native `call:
  alias-adjudication-verdict` stage invokes the LLM (`condition:` on the miss,
  `on_failure: continue`), and `alias_adjudication.py` parses/caches/applies —
  re-emitting `alias-resolution`'s payload with merges applied (so
  `entity_classification` prefers `alias-adjudication` and falls back); pure logic in
  `wiki_creator/alias_adjudication.py`. The cache is still script-side and per book
  (one call, not a fan-out). It is a **separate
  stage on purpose** — `alias-resolution` stays deterministic and offline, so `make
  golden`/`make smoke` stay LLM-free by construction, not by mocking. The cache
  (`processing_output/<slug>/alias_adjudication.json`) is keyed on the roster rows
  themselves, so `WIKI_MAX_CHAPTERS` or any upstream extraction fix cannot replay a
  verdict made for a different roster.
  **The ticket's premise was measured false, and that is what made this cheap.**
  STU-539 was written believing Celaena/Lillian's evidence is only 2nd-person address
  and pronouns, so adjudication would need dialogue attribution (with `coref: true`
  queued as a possible source). It was written against a **5-chapter** cached
  extraction, where the cover identity has not yet been revealed. Re-extract the full
  book and two snippets name both outright: *"Lillian Gordaina was Celaena Sardothien,
  the world's most notorious assassin"* (C40) and *"'Lillian Gordaina doesn't exist,'
  Celaena said"* (C43). No attribution needed, no coref, no embeddings. **Re-measure a
  ticket's premise against a full artifact before designing for it** — a subset run
  (STU-497) answers a different question than the one asked.
  Two consequences for the design. (1) **No candidate generation.** The ticket feared
  `n²` pairs × one LLM call; the roster is 21–71 PERSON entities across the library
  (38 on Throne of Glass), so the whole thing goes in one call and the model does the
  `n²` internally — exactly as `section-filter` reasons over 60 sections at once. A
  co-mention pre-filter was measured and rejected: it cuts 703 pairs to 222 and ranks
  the target **28th**, behind every ordinary co-occurring pair, so it buys a threshold
  nobody could set. (2) **The snippets are filtered, not the pairs.**
  `select_snippets` keeps the ≤5 snippets that name *another roster character* — a
  sentence naming nobody else can only confirm the entity exists. That is what fits a
  38-entity roster into ~14k tokens while keeping the C40 reveal for **both** sides of
  the pair. **A merge must quote text we showed the model** (`parse_merge_verdict`
  drops any pair whose quote is not verbatim in its own snippets): these novels are in
  the model's training data, so without the check a merge sourced from its memory of
  the plot and one sourced from this run's text are indistinguishable afterwards. It
  is the anti-theatre rule applied to a claim rather than a tool call. Merges do not
  chain: A=B then B=C is skipped, because the classifier judged the roster it was
  shown and was never asked for a transitive claim.


- Adjudication is worth **0.83 precision**, and its errors are one shape (STU-543):
  measured over all 15 books, full text, rosters 17–174 (`research/alias-eval`, run
  it with `HF_HUB_OFFLINE=1`). **18 merges, 15 true, 3 false.** Four are judged
  without an oracle — the ground-truth corpora already write down both halves, every
  name book 1 calls a character (`canonical_aliases_book1`) and the confusions a page
  must never make (`identity_confusion_forbidden: ["alias: Daughter of Eve"]` under
  Lucy). **Roster size is not the failure axis STU-543 expected**: 174 entities works
  (Way of Kings), and the 3 false positives come from rosters of 49, 90 and 101.
  It earns its keep on the pair the lexical rules cannot reach: `Wit = Hoid` is found
  from the very sentence STU-538 quoted as *out* of a regex's reach, plus `Brom = Neal`
  / `Eragon = Evan` (the false names they travel under), `Saphira = Bjartskular`,
  `The Witch = White Witch`.
  **All 3 false positives are a character merged into a title held by more than one
  person** — `Nausicaä = Fury` (there are three: Alecto, Tisiphone, Megaera),
  `Glaedr = Ebrithil` ("master": Arya says it to Oromis, Saphira to Glaedr),
  `Eragon = Uluthrek` (Uluthrek is **Angela** — *"Farewell, Firesword. Farewell,
  Uluthrek"*, two people in sequence; the cited quote is *"why did Garzhvog call
  **you** Uluthrek?"*, Eragon asking *her*, which is Solembum with the arrow
  reversed). Each quote is verbatim in the snippets, so the STU-539 grounding check
  passed all three — **presence was all it ever measured** (STU-544). This is
  STU-541's rule from the other end: a title designating **one** person
  (`Captain of the Guard`, `Argetlam`, `Bjartskular`) is most of what the stage buys;
  a title shared by **many** has no referent to merge into.
  Recall is the cost of STU-538's anti-merge bias: 6 pairs the gold names go unmerged,
  all `Eragon`/`Shadeslayer`/`Argetlam` across tomes — `Argetlam` merges in 02_eldest
  and not in 03_brisingr, because the snippets differ per tome.
  **The measurement's first finding was that there was nothing to measure**: 5 of the
  first 8 books produced no verdict at all. STU-561 (argv `E2BIG`, fixed in Studio)
  and STU-564 (truncated-echo recovery) each fail safe, so the stage warned, merged
  nothing, and every pipeline stayed green — the feature did not exist on the large
  books and no reading of the prompt would have said so.
  One loose thread, measured and reversed (STU-573): with STU-564 fixed, Throne of
  Glass yields **0 adjudication merges**, which looks like the deterministic upstream
  now folds `Celaena`/`Lillian Gordaina` on its own — it does not. `entity-clustering`
  is **seeded** from the series registry (`Registry.load_seed_table`), and a re-run of
  tome 1 self-seeds from its own prior `registry.json`, so the pair arrives at
  clustering already joined. Rebuild the cluster with `seed=None` and it splits back
  into `Celaena/Sardothien` + `Lillian Gordaina/Lady Lillian/Lillian`:
  `Celaena Sardothien` and `Lillian Gordaina` share no token, so jaro-winkler keeps
  them apart, and `alias-resolution`'s lexical rules cannot bridge them either
  (`role_symmetric` needs `_names_share_token`; `reveal_words` — `true name`, `real
  name`, `alias` — are absent from *"Lillian Gordaina **was** Celaena Sardothien"*, so
  `_detect_reveal_signal` never fires). The identity in the seed traces to a **prior
  adjudication verdict** (registry decision `strategy: context_adjudication`, the C40
  quote), cached by `write-registry` and replayed by seeding. So STU-539's premise —
  "no deterministic signal proposes that pair" — is **still true**; the `0 merges` is
  seed-replay of the LLM verdict adjudication earned once, not a rule discovering it.
  Adjudication is not redundant. The fold does not survive a cold (registry-less) run.


- A quote that is present is not a quote that proves (STU-544): the STU-539 grounding
  check verifies the cited quote is verbatim in the snippets — *did this come from the
  text or your memory of the plot* — not that the text *supports* the merge. STU-543's
  3 false positives are one shape it cannot see: a character merged into a title held
  by more than one person. The fix is in the **prompt**, not a code gate — proof that a
  quote binds two names to one person is semantic and undecidable deterministically.
  `alias-adjudication.agent.yaml`'s `THE TEST` now reads the quote for the relationship
  (`"A was B"` merges; `"A, a B"` / `"A as a B"` / `"call you B"` do not), and two
  `NEVER merge` rules name the failure modes: a title/class several characters hold
  (`Ebrithil`="master", `Fury` is one of three, `Daughter of Eve`), and a name used to
  **address or ask about a second person** (`"why did they call you X"` — Solembum with
  the arrow reversed). Live on `claude-haiku-4-5`, the new prompt rejects all three
  traps and keeps a genuine cover identity, stable across runs.
  **The deterministic filter STU-544 floated second — refuse a quote naming a third
  roster character — was measured and dropped**: over the 18 verdicts it catches 0 of
  the 3 false positives (their quotes name no roster third) and kills 6 true positives
  whose quotes legitimately name a bystander (`Eragon = Argetlam` names Saphira,
  `The Witch = White Witch` names Aslan). Option 1 only.
  Scoreability: `Eragon = Uluthrek` is now `false_positive` in `score.py` via a
  `identity_confusion_forbidden` entry under Eragon (Uluthrek is Angela's, a
  later-book name hosted on a book-1 character). `Ebrithil`/`Fury` stay human-judged —
  the gold is book-1-scoped and neither has a book-1 host, so scoring them would mean
  inventing hand-written truth. The verdict cache is keyed on the roster, not the
  prompt, so re-measuring the fix requires re-extraction (which regenerates it), not
  just a re-run.
  **STU-2009 added the narrower gate STU-544 did not**: `alias_adjudication.py`
  skips a merge whose quote does not name both sides (canonical or alias,
  `roster.quote_names_entity`), at apply time so cached verdicts pass through it
  too. It kills `King = Tortoise` ("The judge, by the way, was the King", Alice).
  Two refinements keep it from costing recall, both measured by replaying every
  cached verdict (current and `bak_*`): a first-person self-introduction naming
  one side (`self_introductions` in the lang pack: "I'm Neal, and the boy is
  Evan") binds its speaker, who is the unnamed side by construction (`Brom =
  Neal`); and a name also matches with its leading article stripped
  (`canonical_key`), so "the White Witch" names `The Witch`. With both, the
  replay drops King = Tortoise and no true positive.
  **STU-2275 widened what the judge sees and what it can merge, not the bias.** Read in
  The Road to Oz: `select_snippets` kept the guest lists (most other names first), so it
  now ranks a passage by how close the two names sit and cuts its 300 characters around
  them. A bare title (`Emperor`, extracted as ORG) is typed PERSON before the judge, by
  the same `is_person_title` entity-classification uses; a bare title whose chapters name
  two bearers (`King Dox`, `King Kik-a-bray`) is left off the roster. A quote that misses
  a name is replaced only by a shown passage that sets the two names against each other
  (`binding_passage`): "names both" is not enough there, two characters who meet always
  share a passage. One character may hold three names, so a name merges twice, but the
  second time only on a quote that binds the pair; without that the first live run merged
  the Wogglebug's degree (`T. E.`) into Nick Chopper.
  Repeated live runs (three on Claude, three on the local model, per book) found one
  more hole the STU-2009 gate leaves open: a quote that lists the two names ("Bert and
  Bill stopped fighting", "King Dox of Foxville and King Kik-a-bray") names both sides,
  so it merged. A quote that joins them with a coordination connector now merges nothing.
  A shown passage giving one name as the other's ("It isn't Bill, it's Billina", "I shall
  call you 'Billina'", "my name's Bill ... made it Billina") binds the pair too (STU-2308), by the lang pack's `renamings`
  templates: the local model quoted the line naming only Bill, and no apposition form saw it.
  `select_snippets` ranks a window around every mention span (`SPAN_WINDOW_CHARS` each
  side, over `chapters.json`), not the three contexts extraction keeps per chapter
  (STU-2307): Ozma of Oz's `Bill` kept three naming no one, and Dorothy renames her
  `Billina` 354 characters past the last kept one. An artifact without spans falls back
  to the contexts.


- Entity status (STU-488, retrieval mechanism replaced by STU-753 then STU-2018,
  see those bullets below): the `status` infobox slot was declared `MIN` with
  `fallback: unknown` in STU-504 and never populated. It is filled by one
  single-shot call per PERSON entity, fanned out over the engine map (native `call`
  stage since STU-457, per-entity fan-out since STU-753) — the STU-529/STU-539
  shape — as a **wiki-preparation stage** (pre/call/post since STU-457), not a
  wiki-resolution stage: it changes no identity (unlike `alias-adjudication`,
  which entity-classification reads), and resolution is the chain `make golden`
  runs, so it stays LLM-free by construction. Enum is the fandom-wiki convention
  (`alive | deceased | missing | unknown | undead`), labels in
  `base.yaml#chrome.status_*`. **The marker vocabulary retrieves, it does not
  decide** (`cue_words/<lang>.json#status_markers`): that is the whole
  difference from STU-538, which measured 340 fires and 0 true positives when a
  pattern *was* the verdict. "Eragon watched Brom die" carries a death marker in
  both characters' contexts and kills one; the model reads the subject, the
  regex cannot. A marker missing from the vocabulary means a death is never
  surfaced, which means `unknown` — the forgiving direction. Snippet selection
  is two-source because the enum asks two questions: marker-bearing snippets
  prove `deceased`/`missing`/`undead`, the **latest** snippets prove `alive` (a
  novel never says "Eragon is alive"). Both are latest-first — status is the
  state at the *end* of the tome. **A verdict must quote text we showed the
  model** (`parse_status_verdict` rejects any quote not verbatim in that
  entity's *own* snippets): these novels are in the model's training data, so a
  verdict from its memory of the plot and one from this run's text are
  otherwise indistinguishable. **Every failure path renders `unknown`**, the
  slot's own declared fallback: a false `deceased` kills a living character on
  a page nobody will reread and `Registry.accumulate` would carry it forward; a
  false `unknown` says "we don't know". The cache
  (`processing_output/<slug>/entity_status.json`) is keyed on the roster rows,
  so `WIKI_MAX_CHAPTERS` cannot replay a verdict made for a different roster —
  STU-539's premise was measured false precisely because it was measured on a
  5-chapter extraction.
  **The series registry does not carry status**: the wiki is per-tome
  (`output/<slug>/`) while the registry is per-series, so "dead in tome 2 without
  erasing tome 1" is true by construction — tome 1 is never regenerated. The
  ticket's "series page" does not exist (STU-553 decides whether it should, and
  it conflicts with STU-232). `affiliation` is NOT a third slot of this shape:
  `FACTION` is an entity type since STU-505, so a faction change is a dated edge,
  not a scalar (STU-551).
  **The `death` slot (rendering the chapter the verdict quotes) shipped
  alongside `status` and was removed**: measured on Eragon's 4 verified
  verdicts, 3 of 4 derived chapters were wrong — Brom dies around chapter 37 but
  his death slot read "Chapter 61" (where a character later *says* he was
  killed), and Morzan/Marian both died before the book begins and have no death
  chapter at all. The place where the text states a fact is not the place where
  the fact happens, so deriving a chapter from the quoting snippet does not
  work. The in-universe circumstance ("Tué par Durza à Farthen Dûr") replaced it in
  STU-552, and **not as prose**: the ticket proposed the STU-481 `## Déroulement`
  shape, but free prose in an infobox slot is the one non-grounded field, which
  is what `_extracted_fact_value` exists to prevent. It is two optional fields —
  `agent`, `place` — on the verdict this same call already returns, so it costs
  no stage and no LLM call, and there is **no `cause` enum**: an agent means
  someone killed them, a place means they died there, and a death by illness
  renders "Mort à X", which stays true whatever the cause. Each field clears
  three gates: `status == "deceased"`, the name is on the **type-scoped** roster
  (PERSON for `agent`, PLACE for `place`, alias → canonical), and it is
  **verbatim in that verdict's own quote**. The quote gate is the load-bearing
  one and is deliberately stricter than "somewhere in the entity's snippets":
  the slot asserts a link between two facts, and "they rode to Farthen Dûr" one
  sentence from "Durza's blade took Brom" would render where he rode, not where
  he died. A field failing a gate is dropped and the verdict survives — a wrong
  `agent` costs the circumstance, never the `status`. Names render **plain, never
  wikilinked** (`event_infobox_fields`'s precedent): a collated entity has no
  page, so a link would be red, and no edge is drawn, so the STU-501 rule never
  engages. The cache gained a `CACHE_VERSION` because the rows did **not** change
  — same roster, new question — so roster-keying alone would have replayed a
  pre-STU-552 verdict forever and silently. The infobox leaked the death exactly
  as `Statut : Décédé` already did, until STU-567 gated it (below).


- The infobox is spoiler-gated per-row (STU-567): `content_units` still skips the
  infobox by construction (it is not a section), so `wiki_export.render_page`
  gates it directly — `gate_infobox_spoilers` wraps the `status` (unless
  `unknown`) and `death` values in an inline `mw-collapsible` span when
  `generation.spoiler.collapse_after_chapter` is set (byte-identical output
  otherwise). This is the Fandom convention: the value collapses behind a reveal
  toggle, the `Statut`/`Décès` label stays. **No reveal chapter is computed** —
  STU-488 measured deriving one from the quoting snippet 3/4 wrong (the text
  *states* a death nowhere near where it *happens*), and a whole-tome status
  verdict has no sound intra-tome chapter, so the rows are treated as revealed at
  end-of-tome and gated unconditionally. A reader past the death point pays one
  click; the alternative leaks it. Only PERSON declares `status`/`death` infobox
  tokens, so keying on them is inherently scoped. `unknown` is not a spoiler and
  stays open. Toggle chrome is chapter-less: `chrome.reveal_spoiler`.


- Affiliation is a scalar, not a dated edge (STU-551; retrieval mechanism
  replaced by STU-753 then STU-2018, see those bullets below): the `affiliation`
  slot is filled by one single-shot call per PERSON entity, fanned out over the engine map
  (native `call` stage since STU-457, per-entity fan-out since STU-753) — the
  STU-488 shape, a wiki-preparation stage so resolution stays
  LLM-free. The ticket asked for a **dated edge** and three findings refused it.
  (1) Its own acceptance test — tome 3's faction on tome 3's page, tome 1's on
  tome 1's — is true **by construction** under a per-tome wiki, exactly as for
  `status`. (2) The intra-tome date is what STU-488 measured unbuildable: its
  `death` slot derived the chapter from the snippet its verdict quoted and got 3
  of 4 wrong, because the place where the text states a fact is not the place
  where the fact happens; a dated edge has no other date source. (3) There is no
  edge to date — `relationship_extraction.py` filters the co-occurrence graph to
  `type == "PERSON"` in hard code, so no PERSON-ORG edge exists in any artifact.
  Snippet selection is **single-source** where `status` is two-source: nothing
  proves the *absence* of an affiliation, so there is no `alive`-analogue proved
  by acting late. Marker-bearing snippets, latest-first — the latest-first is what
  makes the scalar mean "end of tome" and absorbs an intra-tome switch without
  dating it. **A third rejection rule exists here that `status` does not need**:
  `status` returns an enum member, so verifying the quote verifies the verdict;
  `affiliation` returns a **name**, so the model can quote a real sentence and
  infer the wrong faction from it. The rendered value must appear in the quote,
  verbatim, and **as whole tokens** — a raw substring test accepted `Order` off
  "he ordered the villagers" (STU-541's rule, STU-541's reason).
  **The slot was never "inert", and that nearly shipped a lie.** `base.yaml`
  tells the writer to fill `affiliation` (the infobox brief names it; the
  few-shot demonstrates one), and `_bind_batch_fields` only *overwrites* an
  extracted-fact token when the pipeline has a value — so an undecided character
  rendered the **writer's** inference, which with this stage's ~0 recall is
  almost every character. `status` is immune only by accident of being
  `MIN`/`fallback: unknown`, so `status_label` always returns a string. A
  pipeline-owned fact with no value is now **cleared**
  (`_bind_batch_fields`, STU-572). A declared extracted-fact slot nothing
  computes is a row that never fills: `test_every_extracted_fact_infobox_token_is_computed`
  fails on one, and STU-2235 dropped PLACE `location` and ORG/FACTION `leaders`
  for that reason. Shared roster plumbing lives in
  `wiki_creator/roster.py` (`normalize`, `fold_typography`, `is_quoted`,
  `quote_names_entity`, `quote_names_value`), extracted from `entity_status`
  rather than copied — `normalize`'s typographic folding is the `99a6a71` fix
  and must exist once. (`has_marker`/`latest_first`/`render_roster`/
  `load_cache`/`save_cache` were the pre-STU-753 snippet-selection and
  roster-diff-cache plumbing; deleted when the trio moved to free retrieval —
  see the STU-753 bullet below.)
  **A marker names the relation, never the group.** The first vocabulary included
  `side`, `order`, `band`, `army`, `ranks`, `guild`: `side` alone fired on 28 of
  the ~70 selected snippets ("his side burned sharply", "at her side"), crowding
  real statements out of the 5-snippet budget. Group nouns are what the *value*
  contains; only the relation (joining, serving, swearing, betraying) proves
  membership. Prose-ambiguous single verbs go too — `join` also matches "where its
  neck and shoulders joined", which was Eragon's only marker snippet.
  **Measured: 0 false positives over 2 runs on 47 characters, and ~0 recall —
  because of the book.** `01_eragon` is near worst-case: `join*` pairs with
  `Varden` in five sentences of 907k chars and **none states an affiliation** (two
  are questions; one is Eragon considering it and refusing). **Eragon does not
  join the Varden in book 1** — that is Eldest. The design predicted he did, from
  memory of the series rather than book 1's text: the exact error the agent prompt
  forbids by name, made by the prompt's author in its own measurement plan. So the
  slot rendering nothing there is correct, and the feature **has not been shown
  useful** — a later tome (`02_eldest`, `05_murtagh`) is the measurement that
  would decide, and it is not done. Narnia's species red-flag check is also
  outstanding. Recall is unstable run to run (Brom's one true hit moved on
  identical evidence); precision is not — STU-488 recorded the same asymmetry.


- Species is an attribute, not the collective entity (STU-574; retrieval
  mechanism replaced by STU-753 then STU-2018, see those bullets below): the
  `species` PERSON infobox slot (declared, `genre_gated: true`, inert since
  STU-504) is filled by one single-shot call per PERSON entity, fanned out over the engine map
  (native `call` stage since STU-457, per-entity fan-out since STU-753)
  — the STU-551 shape: a verdict survives only when its species is verbatim in
  a quote that names this entity (`quote_names_value`, lifted to `roster.py`
  and shared with `affiliation`; it is the companion of `is_quoted` — one
  checks the quote is real, the other that the quote names the value). STU-571
  assumed the value was already collected into the
  FACTION bucket (`Elves`, `Dwarves`) and a typing fix would feed it: `Elves` the
  collective noun is an *entity* with its own page; Eragon's `human` is an
  *attribute* of the Eragon PERSON, so extracting the collective says nothing about
  the character. **Genre-gated on `ner.invented_names`**, checked before any
  registry read — a real-world-cast book has no species to attribute, skips the
  stage, and the OPT slot clears (STU-572). Pure logic in
  `wiki_creator/entity_species.py`; a wiki-preparation stage, so resolution
  stays LLM-free.
  **Measured precision 7/7, 0 false positives, over the 3 books with a cached
  registry** (Eragon 6/6: dragon/dwarf/Ra'zac; Narnia 1/1: Tumnus=Faun; ToG 0,
  human cast). Precision is the invariant — a wrong species reads as fact on a page
  nobody rereads — and it is the STU-543/551 anti-false bias, 0-FP.
  **Recall is structurally low, two buckets.** (1) The unmarked human default: a
  novel never says "Eragon was a human", so the slot fills for marked species and
  stays empty on humans — correct for a fantasy infobox. (2) A species absent from
  the language-wide `species_markers` (`cue_words/<lang>.json`): Narnia misses
  `Aslan`=lion, `Beavers`=beaver, `Maugrim`=wolf — those words are not in the
  retrieval net. That is STU-535/537's lesson from the other side: `invented_names`
  is a property of the *world*, but the species *vocabulary* is a property of the
  *book*. A language list covers fantasy staples (elf/dwarf/dragon/faun/giant/
  centaur), not a given novel's named animals; chasing lion/beaver/wolf into
  `en.json` would put book-specific vocab in a language list, which STU-559 forbids.
  The recall lever is per-book species markers in the book YAML (STU-559 shape), a
  fast-follow — not the language net. Shipped precision-first, like `affiliation`
  and `status` before it. Measurement runs the standalone stage on cached
  registries (1 LLM call/book, no re-extraction); no species gold exists, so
  precision is human-judged against canon like STU-543.


- **Point-query verdicts search the book instead of receiving it (STU-753;
  the search loop is superseded by STU-2018, next bullet; the per-PERSON map,
  the fingerprint and the grounding gates below still hold).**
  The trio above (status/affiliation/species) was the last one-call-per-book
  verdict shape left after STU-457; each converted to a per-PERSON agentic
  fan-out, the same `map` shape the four other fan-outs already used (STU-589),
  but with a tool instead of a pre-assembled prompt. Premise: exhaustive-coverage
  tasks (extraction, discover-relationships) need a chunk sweep so every passage
  is seen; a point-query ("is X alive? what faction?") does not — a targeted
  search is less noise for the same evidence. `wiki book add --llm` was the one
  place this repo had already proven the agentic pattern (an agent finding what
  it needs instead of being handed everything).
  **Shape**: each `*-pre` script now emits `entities: [{name, aliases,
  book_dir}]` (identity only — no snippet pack, no marker vocabulary) plus one
  `prompt_fingerprint` covering both the stage's agent yaml and the book's own
  `chapters.json` (`studio_io.prompt_fingerprint`). The `call:` target is a new
  `entity-<slot>-verdicts` pipeline (`entity-status-verdicts`, mirroring
  `discover-relationships`'s outer/inner naming) — a `map` stage fanning out
  one child run per entity over the existing `entity-<slot>-item` leaf pipeline,
  each with `tools: [book-search-search_book]` on its agent and
  `tool_calls: {minimum: 1, required_tools: [book-search.search_book]}` on its
  contract (anti-theatre: the agent cannot answer without having searched). The
  leaf's output contract shrank from a list (`{status: [...]}`) to one object
  per call — there is no roster to enumerate inside a single-entity call.
  **The tool**: `wiki_creator/book_search.py::search_chapters` is a literal,
  case-insensitive substring search over `chapters.json` — never a regex (the
  caller is an LLM tool call; a regex engine on model-shaped input is a
  catastrophic-backtracking surface a substring search never opens).
  `load_chapters` prefers `chapters_resolved.json` over `chapters.json` when
  present (STU-763) — `relationship_extraction.py`'s coref stage persists it
  for `coref: true` books, pronouns replaced by canonical names, so a fact
  stated only through a pronoun search-hits under the entity's own name with
  no grounding-gate change (the returned quote already names the entity).
  `scripts/book_search_tool.py` is the `.tool.yaml` shell executor; it confines
  `book_dir` to the two corpus roots' shape (STU-623's glob, mirrored as a
  regex) resolved under `PROJECT_ROOT`, rejecting path traversal. `book_dir`
  is a `from_context` tool parameter (STU-762, Studio kernel feature): the
  executor resolves it from the stage's own `input.book_dir` rather than the
  LLM's tool call, so it is never agent-supplied and the model cannot echo
  back a different book's path — the regex gate is defense in depth, not the
  only guard.
  **The cache moved to the engine.** The pre stage no longer keeps a
  script-side roster-diff cache to decide `needs_verdict` — the engine's
  per-item resume (STU-605) already skips an unchanged item, keyed on the
  resolved item input (name, aliases, book_dir, prompt_fingerprint), so either
  the agent's prompt or the book's own text changing re-runs exactly the
  entities affected. The post stage still writes the same
  `entity_status.json`/`entity_affiliation.json`/`entity_species.json`
  artifact `wiki_preparation.py` reads (`{"version", "verdicts"}`), rebuilt
  unconditionally from the fresh map output each run — downstream is
  unaffected.
  **Grounding widened, so a name-in-quote gate replaces the old scoping.** The
  pre-STU-753 snippet pack was built per entity, so a quote lifted from a
  different character's evidence failed `is_quoted` by construction — the
  pool it checked against literally did not contain it. Free retrieval
  searches the whole book, so `is_quoted` alone would now accept any real
  sentence regardless of who it names. `roster.quote_names_entity` (the quote
  must literally name this entity or one of its aliases, whole-token) is the
  mechanical replacement, checked before the enum/value-specific gates. It does
  not resolve the co-mention ambiguity within a single sentence ("Eragon
  watched Brom die" names both) — that was always the prompt's job ("WHO THE
  SENTENCE IS ABOUT IS THE WHOLE QUESTION"), in both the old and new shape.
  **The marker vocabulary (`status_markers`/`affiliation_markers`/
  `species_markers` in `cue_words/<lang>.json`) went unread** under STU-753;
  STU-2018 reads it again as the selector's keyword tier.
  **Not (yet) measured against the acceptance criteria STU-753 asked for**: a
  live-provider A/B on The Hobbit (contract pass rate across RALPH attempts,
  verdict agreement with a human check, tokens/wall-clock per entity) needs a
  paid run this environment does not make on its own initiative — see
  `CLAUDE.local.md`. STU-624 (this ticket's cited motivation, "big-book
  verdicts lose the output contract") was independently fixed by model pinning
  before STU-753 shipped — payloads measured under 8&nbsp;KB, first-attempt
  pass — so the context-stuffing premise this shape was meant to attack was
  already false on the one measured case; the value case here is the reusable
  point-query pattern for STU-754/755, not a re-fix of STU-624.


- **Entity-trio evidence is picked in code; the model judges it once
  (STU-2018).** The STU-753 loop let the model decide what to search and when
  to stop (`max_tool_calls: 8`). On the all-local Alice run (athena-qwen38,
  2026-10-06) it made most of ~1000 requests, ~8 per item; 8 items ended on
  `Maximum tool calling iterations (8) reached` with no verdict, and one
  transcript reached 32,735 of a 32,768 window (Ollama truncates silently).
  STU-753 searched freely because a pre-selected pack missed pronoun-only
  facts; STU-763's `chapters_resolved.json` covers those now. Rule: retrieval
  is code with a known size, and the model judges what it is given, once.
  **Selector** (`book_search.select_passages`, deterministic): every paragraph
  of `chapters.json` naming the entity or an alias (whole word, typography
  folded), plus each `chapters_resolved.json` paragraph naming it that is not
  the same paragraph as an original hit (under half its words shared with every
  original hit in the chapter: a coref-only fact). A paragraph over 800 chars
  is cut to an 800-char window on the mention. Candidates are taken in rounds
  across chapters, latest chapter first in each round, paragraphs holding a
  `<slot>_markers` keyword before the rest, and skipped once the next one would
  pass `PASSAGE_TOKEN_BUDGET`; the picked set is returned in book order.
  **Budget**: Studio cannot report a provider's context window, so the budget
  derives from the smallest one configured, the athena-* variants' pinned
  `num_ctx` 32768: a quarter of it, 8192 tokens at chars/4, leaving the system
  prompt, the reply and the estimate's error (denser tokenization outside
  English) inside the window. On Alice that is 122 passages (8191 tokens,
  13 chapters) for Alice herself; minor characters fit whole.
  **Wiring**: each `*-pre` attaches `passages` to its items
  (`book_search.with_passages`), the `entity-<slot>-verdicts` map passes them
  into the item (so per-item resume keys on them), the agents have no `tools`,
  the item pipelines no `max_tool_calls`, the item contracts no `tool_calls`
  floor. Anti-theatre rests on the post stage's gates, unchanged: the quote is
  verbatim in `quote_surface` and names the entity (`quote_names_entity`).
  **The trio reads the original text only (STU-2249)**: its pre stages pass
  `coref=False` to `with_passages`, its post stages to `quote_surface`. A
  pronoun coref links to the wrong character credits one with another's acts,
  and the quote gate accepts the rewritten sentence since it names the
  character; on Alice it added no fact and one wrong `deceased`
  (`research/coref-recall-eval/results.md`). The place/person/org facts and
  relation reconciliation still read both variants. The `book-search` tool plugin stays for
  future agents; relation-reconciliation left it too (STU-2019, below).


- **PLACE facts are a point query, not a graph projection (STU-784).** The
  `type`/`country`/`ruler`/`residents` infobox slots come from `place-facts`, the
  entity trio's pre/call/post shape over the PLACE roster: one call per place
  answers all four, and each claim passes the quote gates alone
  (`wiki_creator/place_facts.py`). `ruler` and `residents` cannot come off the
  relation graph: discovery types PERSON pairs only and has no residence or rule
  type. Both must resolve to a PERSON on the wiki, so they render as live links;
  `country` must resolve to a PLACE, and a `ruler` quote must hold one of the lang
  pack's `ruler_words` or `ruler_titles` (STU-2240: a quote that only names both was
  the whole error on the first live run), not counting one right after a `reflexive_pronouns` entry
  (STU-2246: "se diriger vers" is to head toward), nor a `ruler_titles` entry in
  front of the person's name, unless "of" and this place follow it (STU-2262: "King Galbatorix" does not say king of what), nor one in front of
  another person's name (STU-2267). A ruler may
  rest on two quotes instead, one saying the place is ruled and one giving the person
  a title (STU-2263), so the place's passages also hold the book's titled people. A `country` whose own `type`
  verdict is not one of `country_words` is dropped too: the Palace lies in the
  Emerald City, a city. A lang pack without `ruler_words` (Spanish today) turns
  that list's gate off. `entity-clustering` reads `country_words` too (STU-2294):
  "Land of Ev" and "Kingdom of Ev" are one place, named by the form the book uses most.


- **PERSON facts share the PLACE facts' shape (STU-783).** `person-facts` fills
  `gender`/`age`/`occupation`/`residence`/`hair`/`eyes`, one call per character.
  The lang pack's `person_fact_words` is both the passage keywords and a gate: an
  `age`, `hair`, `eyes` or `residence` quote that holds none of its fact's words is
  dropped, and a `gender` quote must hold a word (or title) of that gender. A pack
  without the key renders none of those five. `residence` must resolve to a PLACE on the wiki.
  Precision is not yet measured on a live run.


- **ORG facts follow the same shape (STU-2192).** `org-facts` asks one call per ORG
  for `headquarters`, `founder` and `status` (`wiki_creator/org_facts.py`).
  Headquarters must resolve to a PLACE and a founder to a PERSON on the wiki, and
  their quote, like a `defunct` status's, must hold a word from the lang pack's
  `org_{headquarters,founder,defunct}_words`: naming both ends of a fact is not
  stating it. The same lists steer the passage picker. An ORG `status` shares its
  token with the character one but not its enum, and has no `unknown` fallback.
  Precision is not yet measured on a live run.


- **The relation graph is reconciled against the roster, not just discovered
  (STU-754).** `discover-relationships`' chunk sweep guarantees every *passage*
  is read once; it does not guarantee every roster *entry* ends up with a
  relation, since a character's evidence can be scattered thin across chunks
  that each individually decided "nothing specific here." `relation-
  reconciliation-pre`/`relation-reconciliation` is a `wiki-preparation` stage
  sitting right after `discover-relationships` and before
  `classify-relationships-pre` (so a recovered pair reaches the classifier,
  and therefore `build-character-graph`, exactly like a discovered one). It
  diffs `relationships_discovered.json`'s pairs against the PERSON roster
  (`relationship_discovery.build_roster`, so `offstage` is excluded exactly as
  discovery excludes it) to find two gap shapes: a roster PERSON in **zero**
  typed pairs (an orphan), and a pair in `relationships.json` (co-occurrence)
  above `_MIN_COOCCURRENCE_FOR_GAP` chunks that never made it into the typed
  graph — STU-715's lesson is why that floor exists at all, a single
  incidental co-occurrence stays a gap nobody queries, not a promotion
  candidate. A pair-gap contributes only **one** endpoint to the query set
  (`pair_key`'s first element) rather than a dedicated pair query — that
  entity's own "who do you relate to" point-query re-surveys the pair anyway,
  which is what keeps volume at "a handful of queries per book" instead of
  `n²`.
  **Reuses the entity trio's shape, not a second discovery stage.** Same
  `map` fan-out (`relation-reconciliation-verdicts` → `relation-
  reconciliation-item`), same model pin, and since STU-2019 the same
  single-shot call over evidence picked in code, no tools. The STU-754 search
  loop ended 4 of 19 Alice gaps (Alice, Dodo, Duchess, Cheshire Cat, all
  central) on its 8-call cap with no answer. `book_search.select_gap_passages`
  reuses `select_passages`' mention gathering (original plus coref-only
  paragraphs) and budget (`PASSAGE_TOKEN_BUDGET`), keeping only paragraphs that
  also name another roster character; partners are ranked by how many such
  paragraphs they share with the gap and picked in rounds (each partner's first
  passage, then each one's second, a partner's own passages spread across
  chapters latest first), so the top co-occurring partners are covered before
  any partner gets a second passage. The passages ride in the item, so per-item
  resume keys on them. The one shape difference from the entity trio: each item
  also carries the book-wide `roster`/`relationship_types`/`sub_roles` (not
  per-item, unlike discover-relationships' per-chunk *subset* roster) — a gap
  query has to be able to name any roster character as the other party, where
  entity-status/affiliation/species only ever decide a value for the queried
  entity itself. A recovered relation is folded through the **exact same**
  `canonicalize_relations`/`valid_relations`/`aggregate` discovery uses
  (`fold_chunk_result`, one "vote" per successful item) — off-roster and
  off-vocabulary are dropped exactly as a chunk's reply would be, and a pair
  discovery already typed is filtered out of the recovered set even if the
  query re-proves it, so this can only ever add a pair, never override one.
  Its evidence must also be verbatim in a paragraph (original or coref-resolved)
  that names both endpoints: book-wide, any real sentence passed, one about two
  other characters included (STU-2212/2218).
  Never fails a run: no discovered graph yet (discover-relationships wrote
  nothing this pass), no registry, no roster, or no chapters all skip cleanly
  and leave `relationships_discovered.json` untouched — the STU-539 fail-safe
  bias, same direction as every other verdict stage in this file.
  **Not yet measured against the ticket's acceptance criteria** (orphans
  found, relations recovered per query, false-positive rate on Alice/Narnia
  against the ground-truth corpora) — that needs a live-provider run this
  environment does not make on its own initiative, same caveat as STU-753's.


- Name-collision policy (STU-506): `registry.py::_merge_duplicate_canonicals`
  used to fold two entities on `canonical_name.casefold()` alone — a PERSON and
  a PLACE homonym became one false entity. Policy is now declared in the book
  YAML `naming` block (pure logic in `wiki_creator/naming.py`):
  `collision_policy: disambiguate` (default) | `merge` (legacy fold) | `fail`
  (raise on cross-type homonym), `merge_requires_same_type` (default true — puts
  `entity_type` in the merge key so homonyms coexist), `disambiguator.template`
  (`"{name} ({type_label})"`) and `alias_arbitration.order` (`[canonical_owner,
  mention_count, first_seen]`). Invariant 1 went from "true by construction" to
  "true by policy": `Registry.validate()` keys alias ownership on
  `(casefold, entity_type)`, so two records with the same `canonical_name` and
  different types validate; `_resolve_alias_collisions` buckets per type and
  arbitrates via the configured order. `from_artifacts(..., policy=)` defaults to
  the safe posture (goldens unchanged — the fixture has no cross-type homonym);
  `write_registry.py` passes `naming_policy(book_cfg)`. Title disambiguation runs
  once in `assemble_wiki_pages.py` (the `wiki-page` stage the `unique-page-title`
  validator checks and export renders): different-type pages that would share a
  `page_filename` get the type label appended, so the flat MediaWiki namespace
  stays collision-free. Scope is `from_artifacts` only — cross-tome type
  arbitration in `Registry.accumulate` is governed by the STU-512 canon policy,
  not this one. The 11 Throne-of-Glass `entity_overrides` are `force_type`
  (classification), not collision rustines, so removing them needs a real spaCy
  run to verify — left in place.


- Packed spine items (STU-727/728): a Project Gutenberg EPUB puts a dozen chapters
  in one spine item and declares their boundaries only as `file.xhtml#anchor`
  entries, so the one-chapter-per-spine-item rule collapsed 16 of 21
  `public_domain/` books into 1-5 "chapters" with nothing warning. `parse_epub`
  splits such an item at those anchors: a marker before each resolving anchor in
  document order, one run of the text pipeline, split the flat text on the marker.
  **Two contents sources, never unioned** — the EPUB TOC, and the book's own printed
  LIST OF CHAPTERS (`_build_printed_contents`: the densest `table`/`ul`/`ol` of
  in-file fragment links in the spine). The printed one wins only where it declares
  **more sections than the whole TOC**: The Road to Oz anchors 6 in its TOC and
  prints 24, the Patchwork Girl 8 against 27 — 4 → 26 and 10 → 31 chapters. Over all
  21 `public_domain` books the other 19 stay **byte-identical**, and `make golden` /
  `make smoke` are untouched by construction (a library TOC yields no fragments, and
  those books print no in-file contents).
  Three things are load-bearing. (1) **The gate counts TOC *entries*, not fragments**
  (`_count_toc_entries`). A commercial EPUB declares one whole-file entry per
  chapter, so a fragment count reads its TOC as declaring nothing and lets any
  three-link endnote list supersede it — and since a sub-minimum segment is
  *dropped*, that leak costs prose without moving the chapter count, which is why
  the test asserts the note text survives rather than the count. (2) **A `<div>` is
  not a contents container**: it also wraps the list, so it absorbs whatever sits
  beside it — dracula, Ozma of Oz and Dorothy and the Wizard each print a 20-27-entry
  `Page_N` list of illustrations that would cut their chapters mid-scene. (3) **The
  mark is planted before `_flatten_inline_markup`**: a printed contents anchors an
  empty `<a id=…/>`, and unwrapping that tag erases the anchor.
  **`01-the_call_of_cthulhu` stays at 1 chapter here, and that was measured, not
  skipped.** Its 3 sections are marked only by CSS class (`<hr class="chap">` +
  `<p class="ph1">`), and `hr.chap` is not a chapter boundary: dracula prints 32 of
  them for 32 chapters (every boundary would move) and glinda_of_oz 35 for 28 (the
  count would change), both correct today. It is reached by declaring the mark
  instead (STU-736, below).
  Splitting changes chapter text, so it moves every STU-489 mention offset on the two
  recovered books; `public_domain/l_frank_baum/oz/output/05-the_road_to_oz/` is a
  rendering of the 4-chapter parse and is stale until a re-run.

- A cut file opens mid-chapter (STU-735): the converter that packs a dozen chapters
  into one spine item also **cuts that item into several files, mid-chapter**, so the
  second file opens on the tail of the previous chapter with no anchor in front of it.
  `_split_item_chapters` emitted that lead as a section of its own, titled by the raw
  filename (`_extract_chapter_title`'s last fallback) — 26 chapters where The Road to
  Oz has 24, and its chapter 11 split across two entries, so nothing downstream read
  it whole. `_continues_previous` appends it instead.
  **The discriminator is the previous item's last segment, not the lead's size or
  title.** A lead is a tail only when the previous item ended *inside* a chapter, i.e.
  its last emitted segment opened at an anchor (`"#" in chapters[-1]["id"]`). The rule
  can never be "always append": the anchorless lead of the **first** content item is
  genuine front matter on every book (`test_packed_item_keeps_substantial_front_matter
  _before_first_anchor`), and a lead following a **whole-file** chapter follows a file
  boundary that was already a chapter boundary.
  **The defect was never the two books the ticket named — it is 8 of the 21, and the
  EPUB-TOC path (STU-727) has it as badly as the printed-contents path.** Every one of
  the 13 leads was read at its boundary and every one is a mid-sentence continuation:
  dracula's `item4` is 26860 chars of chapter VII (whose own segment was 3070) titled
  `CHAPTER VIII.`, because the item's first heading belongs to the *next* chapter.
  Measured over all 21 `public_domain` books, chapter counts go dracula 32→30,
  journey_to_the_centre 48→46, ozma_of_oz 34→32, dorothy_and_the_wizard 26→24,
  road_to_oz 26→25, patchwork_girl 31→28, rinkitink 28→27, tin_woodman 29→28; the
  other **13 are byte-identical**, and no chapter but the 13 welds moved a byte.
  `make golden`/`make smoke` are untouched by construction (a library TOC yields no
  fragments at all).
  Two things are load-bearing. (1) **`pg-footer` is absorbed and then cut back to
  nothing**, which is why 13 books survive: its anchorless lead follows an
  anchor-terminated item on nearly every book, so the rule welds it onto the last real
  chapter — and it *opens on the `*** END OF THE PROJECT GUTENBERG EBOOK ***` marker*,
  so `strip_gutenberg_boilerplate` truncates the merged chapter at `m.start()` and
  returns it byte-identical. (2) **The `_clears_min_chars` gate stays where it was**,
  deciding whether the lead is material at all before the tail question is asked. It
  keeps the odyssey byte-identical — its `item4` lead is a 74-char Italian dedication
  that would otherwise weld onto the `Contents` section — at the price of one measured
  leftover, journey's 89-char `item7` tail, which is genuine prose still dropped as it
  was before. Below the bar the lead is dropped exactly as pre-STU-735.
  Merging moves the STU-489 mention offsets on all 8 books, so their cached extraction
  must be re-run (STU-737). Four have committed rendered output that is now stale:
  `oz/output/{03-ozma_of_oz,04-dorothy_and_the_wizard_in_oz,05-the_road_to_oz}` and
  `oz/output/_series`. No `library/` book is affected.

- The chapter mark a book prints is declared by its reader (STU-736): the book YAML
  `parsing.chapter_marks` holds, verbatim, the lines this edition prints to open
  each section, and `parse_epub` splits at the leaf block printing each one — a
  third contents source beside STU-728's two, and like them never unioned with
  another (a book declaring marks reads no TOC fragment and no printed contents).
  `01-the_call_of_cthulhu` goes 1 → 4 sections: the 3 the novella prints, plus the
  title page / transcriber's note / epigraph lead STU-728 already keeps rather than
  drops.
  The **value names the book, never the markup**: the reader who transcribes
  `1. The Horror in Clay.` needs to know the novella and nothing about us, where a
  book YAML holding `hr.chap` would be the class-name rule this exists to avoid —
  32 marks for dracula's 32 correct chapters, 35 for glinda_of_oz's 28, 6 for
  Cthulhu's 3, so it is wrong on all three books at once.
  Three properties are load-bearing. (1) **Only a leaf block is the mark**
  (`_leaf_blocks`): a wrapper prints the same text, and cutting there too would
  leave a sub-minimum segment the length gate drops — the section, silently.
  (2) **Matching is on the printed line, whitespace-collapsed** — the YAML holds
  what the page shows, the markup holds whatever the typesetter's line breaks and
  `&#13;` charrefs (STU-531) left between the words. (3) **A declared mark the book
  never prints warns**, and a malformed `parsing.chapter_marks` raises
  (`chapters.declared_chapter_marks`) rather than degrading — a chapter mark
  silently ignored is the STU-470 shape.
  Measured: all 21 `public_domain/` EPUBs re-parsed with each book's own YAML, the
  20 declaring nothing byte-identical on `chapters`; `make golden` / `make smoke`
  untouched (the fixture novella declares no marks). Value is one novella, and the
  mechanism is the point — the next edition that marks its chapters typographically
  has no other way in.

- Block dropcaps (STU-532): a dropcap can be its own **block**, not its own span
  — `<p>I</p><p>n a hole…</p>`, The Hobbit's opening sentence. Inline flattening
  cannot reach it, so `_mark_paragraph_breaks` used to put a paragraph break
  inside the word. `_merge_block_dropcaps` rejoins it, between
  `_flatten_inline_markup` (so `<p><span>I</span></p>` has already collapsed) and
  `_mark_paragraph_breaks` (whose mark would outlive the block it decomposes).
  This is **not** the STU-519 regex coming back: that one guessed from flat text,
  where `P`+`edro` and `A`+`silvery` are indistinguishable. This reads markup
  while the tree still stands — a block holding one capital, followed by one
  resuming lowercase. A lone capital is a legal word; a lone capital as an entire
  paragraph, with the next paragraph resuming mid-sentence, is typesetting. The
  gate that matters is the lowercase one: drop it and `<p>A</p><p>Silvery
  cloud…</p>` welds, which is exactly the 7361-token corruption STU-519 deleted.
  Verified by re-parsing all 16 EPUBs: it fires **once**, on the Hobbit sentence,
  nowhere else. It also removes a paragraph break, so it shifts every STU-489
  mention offset downstream of it in that chapter — no book in the library but
  The Hobbit is affected, and the fixture novella has no such shape (goldens
  unchanged).

- Carriage returns (STU-531): `clean_chapter_text` normalizes `\r` like `\n`.
  It never comes from line endings — not one EPUB in the library holds a `\r`
  byte — but from **`&#13;` charrefs**, which `html.parser` resolves at parse
  time. 6 of 16 books ship them (le-jeu-de-lange 11249, Murtagh 7506, Eragon
  7057, Brisingr 6055, hollow-star 4655, Narnia 970). Most sit between blocks and
  die as whitespace-only strings under `get_text(strip=True)`; the ones inside a
  block reached the output, leaving a raw `\r` in **1192 blocks** of chapter text
  and titles like `PALANCAR\r VALLEY`. So "no HTML entities reach here" was true
  and still not enough: charrefs resolve *to characters*, and the cleaner has to
  handle the character.

- Dropcaps (STU-519): word-splitting markup is rejoined in `parse_epub` by
  `_flatten_inline_markup` — inline tags (`span`, `em`, `sup`, `a`, …) are
  unwrapped and `soup.smooth()` merges the adjacent strings, *before*
  `get_text(separator="\n")` can turn a tag edge into a word boundary. That is the
  only correct place: once the text is flat, a dropcap fragment (`P`+`edro`) and a
  real one-letter word (`A`+`silvery`) are indistinguishable — no regex and no
  lexical-frequency check separates them (`wordfreq` scores `ove` and `ather` as
  valid English, so it misses `M`+`ove` / `F`+`ather`, the library's only real
  dropcaps). The old `clean_chapter_text` step 5b regex merged *any* isolated
  capital + lowercase word and was pure corruption: 7361 distinct bogus tokens
  across the 16 EPUBs (`Asilvery` — NER-tagged PLACE and eligible for a wiki page —
  plus `Smajuscule`, `Aà`). STU-519 recorded "only two markup shapes in the
  library actually split a word, both span-based" (Eragon's small-caps chapter
  openers `D<span>ISCOVERY</span>` and Hollow Star's `f_dropcapital`) — the
  STU-525 harvest falsified that on both counts. Twelve conventions split words
  across 13 of 16 books, `<small>`/`<em>`/`<sup>`/`<b>`/`<i>` as well as `<span>`
  (see `tests/fixtures/markup/`), and the shape STU-519 called absent from the
  library — the block-level dropcap — is the first sentence of The Hobbit, now
  handled by `_merge_block_dropcaps` (STU-532). The survey found what it went
  looking for; the number was never a census.
  `first_person_artifact_tails` (`entity_extraction.py`, kills `Iwould`/`Ihave`) is
  NOT dead — it now catches only genuine source typos (throne-of-glass has one real
  `Isay`), which is what it was reduced to, not what it was written for. Note
  `ebooklib` pretty-prints XHTML on `write_epub`, inserting whitespace between
  sibling spans — an epub round-trip in a test cannot reproduce real dropcap markup,
  so test `_flatten_inline_markup` on the markup string directly.

- `clean_chapter_text` is audited, not accumulated (STU-519): every step was
  disabled in turn and the whole library re-parsed to see what it actually did.
  Five of ten did nothing. Three were deleted because they are **unreachable** given
  the function's only production caller (`get_text(separator="\n", strip=True)` over
  BS4-parsed HTML): `html.unescape` (html.parser resolves charrefs at parse time —
  and on already-unescaped text it would eat a literal `&nbsp;` an author wrote),
  and the two paragraph steps (that `get_text` returns `"\n".join` of non-empty
  stripped strings, so `\n\n` could not occur — chapter text had no paragraph
  structure at all; STU-523 restored it, see below). Two more are inert on this corpus (NFC, ligatures: 0/1102) but
  kept — they are not structurally unreachable, another publisher plausibly ships
  NFD or `ﬁ`. Two were deleted as **actively harmful** band-aids over the markup
  split `_flatten_inline_markup` now fixes at the root: `Àla`→`À la` only ever undid
  step 5b's own damage and broke the real toponym `Plaza dels Àngels` into
  `À ngels`; the `I 'll`→`I'll` repair had one genuine target (an inline split, now
  fixed upstream) against two corruptions of Eldest dialect (`I 'ope` → `I'ope`).
  When a step here looks dead, measure before deleting — and when it looks alive,
  check it is not just undoing a neighbour.

- Paragraph structure (STU-523): `chapters.json` content carries block boundaries
  as `\n\n`. `get_text(separator="\n", strip=True)` drops whitespace-only strings,
  so a break cannot ride on whitespace: `_mark_paragraph_breaks` inserts a NUL
  (`_PARAGRAPH_MARK`) after every `_BLOCK_TAGS` element and `clean_chapter_text`
  turns each run of marks into one `\n\n`. Three constraints are load-bearing and
  each has a test. (1) The mark goes *after* the tag, not inside it, so
  `_extract_chapter_title`'s `heading.get_text()` stays clean. (2) It runs *after*
  `_flatten_inline_markup` — both mutate the same tree, and marking a tag about to
  be unwrapped strands its mark mid-word (STU-519). (3) Marks come from markup
  only, never from source whitespace, so the blank lines pretty-printed XHTML
  sprinkles inside a `<p>` are not paragraph breaks. `<br>` is deliberately not a
  block tag: it is a soft line break (verse, addresses) and stays a space.
  Every `\n\n` is +1 char over the space it replaced, so **it shifts every STU-489
  mention offset** — the seed (`gen_seed.py`, which rebuilds the chapter text
  itself and must mirror parse_epub's joining) and the goldens were regenerated.
  Offsets survived because every consumer is self-consistent: extraction computes
  them from the same text, `Mention.window` and `gliner_ner.windows` slice
  `doc.text` verbatim. `research/ner-eval/chunking.py` still splits on `\s+` and
  is paragraph-blind — it is eval scaffolding for the retired `wiki-ner-en`, so it
  was left alone; paragraph-aware chunking and dialogue attribution are the
  follow-ups this unblocks.

- Section filtering (STU-529): what counts as front/back matter is **classified**,
  not matched. The two `chapters.py` frozensets are gone; `is_frontmatter_chapter`
  is a dict lookup on a `frontmatter: true` tag, and the `section-filter` stage
  (between `epub-parse` and `entity-extraction`) sets it from one LLM verdict per
  book. Since STU-589 that verdict is a **pre/call/post split**, not a subprocess:
  `section_filter_pre.py` builds the classifier input and decides cache hit/miss, a
  native `call: section-filter-verdict` stage invokes the LLM (`condition:` on the
  miss, `on_failure: continue`), and `section_filter.py` parses/caches/applies. They
  were tuned on the 16
  library EPUBs and failed silently elsewhere — the wiki-ner-en shape (STU-521) one
  layer down; they also leaked 11 sections titled `Copyright`/`Dedication`/`Contents`
  because those words were only in the *ID* set while real EPUBs use opaque ids
  (`cop`, `ded`, `id_4`). Four things are load-bearing. (1) **The stage is not inside
  `parse_epub`** — extraction stays deterministic/offline, and `make golden`/`make
  smoke` are LLM-free *by construction*, not by mocking; move the call into
  `parse_epub` and both need an API key. (2) **The `opening` snippet** (200 chars,
  `section_filter.OPENING_CHARS`) — with only `id | title | chars` the model cannot
  tell Murtagh's in-world `Argument` ("Behold, the land of Alagaësia") from a
  marketing synopsis and drops both; it decides on one axis, inside vs outside the
  fiction (the STU-507 `editorial_stance` lens). Way of Kings' `index_split_001.html`
  is ACKNOWLEDGMENTS, not a chapter — judging by title and length alone gets it
  backwards. (3) **Bias toward keep**: every failure path (missing verdict, timeout,
  unparseable verdict, hallucinated id) keeps every section and warns. A false keep
  is one visible junk entity; a false drop deletes a real chapter silently, in a book
  we will never read. (4) **The cache is keyed on the rows themselves**
  (`processing_output/<slug>/section_filter.json`), so `WIKI_MAX_CHAPTERS` can't
  replay a verdict made for a different section list. It is tags, never removal —
  `chapters.json` stays complete and the STU-489 offsets don't move.

- `entity_extraction.py` keys chapter mentions by chapter ID, not chapter title.

- Three passthrough stages are gone (STU-590): `merge_entities.py`,
  `save_relationships.py` and `verify_entity_types.py`. `merge-entities` only
  re-emitted `resolve-clusters`' `{entities, narrator}`, so `relationship-extraction`
  and `alias-resolution` read `resolve-clusters` directly (the narrator-required
  assertion is re-asserted by the `alias-resolution` contract). `save-relationships`
  was a pure passthrough whose only effect was writing `relationships.json`; that
  disk write is now folded into `relationship_extraction.py:main` (the pattern
  `entity_classification.py` already uses). `verify-entity-types` was a no-op on the
  whole library (no book YAML declares `verify_entity_types: true`), so removing it
  is a pipeline-YAML change; `split_clusters.py` reads `entity-clustering` directly.

- `split_clusters.py` and `relationship_extraction.py` are intentionally tolerant of missing `file_path` in unit-test mode.

- `generate_wiki_pages.py` must run after `wiki-preparation`; it consumes `wiki_inputs/<slug>/batch_*.json`.

- A page item that copies a copyrighted book is re-rolled once (STU-2318):
  `CopyGuardRunner` checks each item output against the copyright-check n-gram
  index of the EPUB and re-requests it as `attempt: 2` with the copied passages
  named in the prompt; the different prompt is a new item key, so the probe
  collects it with the forbidden-name retries and the second `wiki-pages` call
  runs it. An output that still copies is an item error: a single-shot page
  stubs `_failed` (assemble drops it), a section is left out. Public-domain
  books build no index (STU-637). Synopsis and event pages get the same re-roll
  (STU-2322) through their own split: a `*-probe` stage after the first call
  emits the copied pages as attempt-2 items, a conditional `*-retry-verdict`
  call runs them, and the post stage keeps the retry, or stubs the page
  `_failed` when it still copies.

- `generate_book_synopsis.py` (SP4) consumes `events.json` (SP0) and writes `processing_output/<slug>/book_synopsis.json`; `assemble_wiki_pages.py` appends that page to the export flow and `wiki_export.py` renders it at the wiki root (`Synopsis.wiki`, no infobox/categories, `entity_type: SYNOPSIS`). If `events.json` is absent, the stage warns and skips — it never fails the run.

- `generate_event_pages.py` (SP3/STU-481, STU-502) consumes `events.json` (SP0) and writes `processing_output/<slug>/event_pages.json` — one `EVENT` page per event with `salience >= threshold` (default `0.7`, raised from `0.6` in STU-502 to drop the low-value long tail) that has ≥1 participant. Title and infobox `{participants, lieu, chapitre, issue}` are built deterministically from the event; the writer LLM only authors the `## Déroulement` prose (grounded, spoiler-safe via forbidden_names). To stop the writer paraphrasing the title (STU-502), `build_event_prompt` injects the `DEFAULT_CONTEXT_WINDOW` (=3) neighbouring events before/after in narrative order as **read-only** NARRATIVE CONTEXT — background to situate the event (what leads up to it / what it brings about), never facts to attribute to it; `neighbor_context` windows the full events list, so context spans below-threshold neighbours too. `assemble_wiki_pages.py` appends the pages; `wiki_export.py` renders each under `output/wiki/events/` with `Infobox_event` + `[[Category:Événements]]`. Thresholds are configurable via book YAML `generation.event_pages` (`salience_threshold`, `max_pages`, `max_tokens`). Absent/empty `events.json` warns and skips — never fails the run. Titles are the full event description (grounded, unique) — LLM-named events are a possible fast-follow.

- Offstage names (STU-716): an entity whose every occurrence sits **inside quoted
  speech** is flagged `offstage` by `entity-classification`, which caps its tier at
  `figurant` and drops it from the `discover-relationships` roster
  (`relationship_discovery._in_roster`). The defect is Alice's `Tortoise` — the
  Mock Turtle's pun on his schoolmaster's name, three sentences of reported speech
  in one chapter, which cleared `min_mentions_absolute: 3` exactly and reached the
  pages with a `mentor` relation on the Mock Turtle's infobox. The relation is an
  accurate reading of the sentence; the sentence is a joke about a name, not a scene
  between two characters.
  **The signal reads the chapter text, not the extracted mentions**, and that is the
  whole difference between a usable rule and a harmful one. Scored on the extracted
  spans (`mention_spans_by_chapter`), Alice flags 4 entities and 2 are real —
  `Bill` and the `Duchess` are on the page, but the extractor caught only their
  in-dialogue mentions, so the signal inherited an extraction gap and dropped 4 true
  relations (`Alice ↔ Duchess`, `Duchess ↔ White Rabbit`, …). Matched against the
  text (case-sensitive, whole-word, over canonical + aliases) it flags exactly
  `Tortoise` and `Mabel`, and the only relation lost in the library is
  `Mock Turtle ↔ Tortoise`. Measured over the 8 books with cached artifacts
  (`entities_classified.json` + `chapters.json`, no re-extraction, no LLM): 0
  offstage on le-jeu-de-lange, the Hobbit; 6 on Eragon (`Vrael`-class offstage
  legends and false names, no tier moved); 4 on Narnia (`Sons of Adam` /
  `Daughters of Eve`, forms of address STU-543 already lists as forbidden
  confusions, demoted from principal/secondary); 8 on Notre-Dame, all of them
  extraction junk (`Yes`, `Apple`, `Tis well` — the STU-701 class), which the cap
  demotes off the principal/secondary pages for free.
  Two properties are load-bearing. (1) **Nothing is dropped**: an offstage name
  keeps its page (Mary Ann is offstage-but-real and must stay), it just stops
  asserting relationships and can never rank above `figurant` — the STU-538/543
  anti-invention bias, where a false page is a page that is still correct and a
  false relation invents canon. (2) **No chapter text, no signal**:
  `classify_entities` without `chapter_texts` flags nothing and leaves every tier
  where it was, so a stale artifact set still classifies. That also means the
  signal is scoped to the chapters present — a `WIKI_MAX_CHAPTERS` run flags what
  is offstage *in that slice* (throne-of-glass's 5-chapter cache flags `Rifthold`,
  which the full book puts in narration), the STU-497/539 subset trap in its usual
  form. Quote detection (`wiki_creator/quoted_speech.py`) handles `“ ”`, `« »`,
  `„ “` and toggling `"`, treats an unterminated opener as running to the end of
  its paragraph (speech continuing across paragraphs), and does **not** detect
  dash-introduced dialogue — a book using it has no offstage entity rather than a
  wrong one.
  Cross-tome, `Registry.accumulate` ANDs the flag: a character spoken about in tome
  1 who walks on in tome 2 is onstage in the series registry.

- A multi-word name is counted in the chapter text (STU-2277), whatever its case
  and outside the sections tagged `frontmatter` (read from `epub_data.json`),
  because the extractor misses a lowercase epithet ("the shaggy man"). A one-word
  name, or an article plus one word, keeps the extracted count, read off the
  uncapped `mention_spans_by_chapter` (STU-2282), not the stored passages
  (`mentions_by_chapter`, at most 3 per chapter): counting passages put the two
  on different scales, so a multi-word name outranked a one-word one mentioned
  as often. An artifact without spans counts passages. The extracted count is the
  floor for a name the text spells another way.

- Notability tiers (STU-509): the book YAML `notability` block is the single source
  for importance thresholds — it replaced `thresholds: auto`, whose explicit form
  (`characters`/`locations`/`organizations`, keyed by domain nouns) was deleted. That
  form was dead (every book said `auto`; the explicit shape only ever existed as a YAML
  comment) and was the root of two defects: it had no key for `EVENT`, so switching to
  explicit thresholds dropped every event to `figurant`, and its documented `min_chapters`
  was never parsed. `notability` is keyed by real entity types, so `per_type.EVENT` is
  reachable by construction. `compute_thresholds` resolves `{type: {tier: {min_mentions,
  min_chapters}}}`; a tier needs BOTH gates, and failing one falls through to the tier
  below (`min_chapters` absent → 0 → never binds). `strategy: percentile` (default) cuts
  thresholds from the book's own distribution, so tiers are NOT comparable across tomes —
  a series wanting stable tiers pins `strategy: absolute`. Below
  `min_entities_for_percentile` (default 4) entities of a type, percentiles are
  meaningless and `fallback_absolute` is used instead. Defaults reproduce the old
  percentile behavior exactly; the only golden change was the stat rename
  `thresholds_used: auto` → `strategy_used: percentile`.

- Absolute notability on the multi-tome series (STU-513): `inheritance` and
  `hollow_star_saga` pin `strategy: absolute`; every other book keeps the
  percentile default. The cuts are the 0.90/0.60/0.10 percentiles of the
  **series-pooled** mention distribution (inheritance PERSON `126/18/3` from 496
  entities over 6 tomes; hollow_star_saga `83/20/3` from 280 over 4), so a
  mention count means the same tier in every tome. Re-cut in STU-2287 from the
  post-STU-2282 counts (a one-word name counts every mention): the STU-513 cuts
  (inheritance `41/9/3`, hollow_star_saga `40/10/3`) promoted 32 of Eldest's
  PERSONs to `principal`, 10 now. A change to how mentions are counted moves
  the pooled distribution, so re-cut these after one. `PLACE`/`ORG` get `per_type`
  cuts because their distributions differ from PERSON's (inheritance PLACE
  `53/13/3`, ORG `292/116/3`; hollow_star_saga PLACE `13/8/4`, ORG `12/5/3`).
  Inheritance has only 13 pooled ORGs, as few as its 13 EVENTs. ORG keeps its
  own principal/secondary cuts because its counts (14 to 378) sit above
  PERSON's: the fallback would put 12 of the 13 at secondary or above, against
  7 with its own cuts. Its figurant cut is
  pinned to the series floor (3), because a p10 of 13 samples is just the
  smallest count seen (14) and would drop any later ORG below it. EVENT counts
  (3 to 20) sit inside PERSON's range, so `EVENT`/`OTHER` take
  `fallback_absolute`.
  The metric that justifies the change is **inversions** — the same character
  ranked LOWER in the tome where it is mentioned MORE. Percentile produced 11
  in inheritance (`Elva` 52 mentions → `secondary` vs 12 → `principal`) and 4 in
  hollow_star_saga; absolute produces 0 by construction. Tier *changes* are not
  the defect and must not be "fixed": Brom goes 128 mentions → 6 between tomes
  because he dies, and dropping to `figurant` is correct. Absolute cannot reach
  zero tier changes at comparable mention counts either (19 → 7 in inheritance)
  — a step function always has a boundary, and two close counts can straddle it.
  `04.5_tales-of-alagaesia` is an anthology (top character peaks at 29 mentions
  where the novels reach 310) and takes the series cuts like every other tome,
  which leaves it `2/11/24` on PERSON (`0/5/41` under the STU-513 cuts). Exempting it to
  `percentile` was tried and reverted: its own p90 sits at 8, so it promoted
  entities the novels rank lower and **re-introduced 9 inversions**, all against
  it (`Angela` 12 mentions → `principal` there vs 40 → `secondary` in
  `04_inheritance`). Nothing is lost by not exempting it — those characters hold
  their principal pages from the tomes where they carry the story, and STU-488
  (one accumulated entity across tomes) needs the tomes to agree on a tier.

- `classify_relationships.py` (a `wiki-preparation` stage) folds the co-occurrence graph onto canonical entities via `registry.alias_table()` before classifying (STU-435). The graph is built at mention level (pre alias-resolution), so surface forms of one entity (`Chaol Westfall` / `Captain Westfall`) are collapsed, counts summed, `chapters`/`sample_contexts` unioned — one classification per canonical pair. Requires `registry.json` (written by `write-registry`); degrades to unfolded edges if absent. Fold logic is pure in `wiki_creator/relationship_fold.py`.

- classify-relationships batches pairs per call and grades a discovered pair's
  confidence without a second LLM call (STU-751), two independent cuts on the
  same stage (49 calls / $3.76-equivalent / 27% of the Alice run). **Batching**:
  `classify_relationships._batched` groups up to `_BATCH_SIZE` (6) pairs into one map
  item, closing a batch early once its estimated tokens would pass half the
  provider's window less the classifier's system prompt (STU-2021: six Alice pairs
  reached ~31k of athena's 32k and timed out; a lone oversized pair has its
  contexts trimmed, never dropped). STU-2250: the classifier stage included
  `input`, so Studio rendered the batch twice (STU-2214's doubling) and four of
  nine Alice batches still overflowed; chars/4 was never the error, it slightly
  overestimates this JSON (~4.5 chars/token measured). The
  window is `STUDIO_BULK_CONTEXT_TOKENS`, 32768 unset, since Studio cannot report it — `over: input.batches` instead of `input.pairs`
  (`.studio/pipelines/classify-relationships.pipeline.yaml`), each item
  `{"pairs": [...]}` classified by one `relationship-classifier` call returning
  `{"classifications": [...]}` in the same order. The child pipeline kept its
  name (`relationship-classifier-item`) rather than rename — the offline eval
  dispatcher (`_run_studio_classifier_item` in `relationship_extraction.py`,
  called by `research/relation-eval/runners/{measure_classifier_verdicts,
  run_cooccurrence_classified}.py`) also goes through it, so it now sends a
  batch of exactly one and unwraps `classifications[0]`
  (`_unwrap_single_classification`) rather than needing its own pipeline.
  **Cost accepted**: resume/failure granularity coarsened from pair to batch —
  a failed batch retries every pair in it, and `relationship_classifier_validator
  .validate_batch` fails the WHOLE batch on one bad classification, so the
  group regenerates all `_BATCH_SIZE` pairs, not just the offender.
  **Deterministic confidence**: `relationship_discovery.aggregate` (STU-556's
  fold) now grades each pair's `confidence` itself, from the discovery vote
  pattern already in `slot` — unanimous agreement across chunks that voted the
  primary type, plus at least one surviving evidence quote, is `explicit`;
  bare-majority agreement is `inferred`; a primary type only a minority of
  chunks proposed, or no evidence at all, is `interpretation`
  (`_pair_confidence`). This grade must be added to `relationship_fold
  ._CARRIED_FIELDS` or it is silently dropped when `classify_relationships.py`
  folds surface edges before classifying — the fold only carries fields it is
  told to (STU-583's mechanism), and `confidence` joining `relationship_type`/
  `evolution`/`evidence` there is what makes it survive to the classifier.
  Downstream, `classify_relationships._PROSE_KEYS` no longer includes
  `confidence` for a pre-typed pair, so a classifier-returned grade — even a
  stray one the agent wasn't supposed to produce — cannot overwrite the
  deterministic value already on the pair. The agent prompt (STU-556's
  AUTHORITATIVE TYPE branch) tells the model to return `confidence: null` for a
  pre-typed pair, and the validator's `check_confidence_graded` rejects a
  non-null grade there (keyed on the *pair's own* `relationship_type`, not the
  classifier's output — i.e. "was this pair pre-typed", not "did the model
  decide a type"). The legacy co-occurrence path (no `registry.json`, or no
  `relationships_discovered.json` at all) is untouched: the classifier still
  types those pairs itself and grades its own confidence, exactly as before.
  **Migrates for free**: `relationships_discovered.json` on disk from before
  this ticket carries no `confidence` field, so a re-run of
  `discover-relationships` is needed to backfill it — but that re-run is cheap,
  since `aggregate()` is pure and re-runs over the engine's per-item resume
  cache (STU-605) without a single new LLM call, the same mechanism that lets
  any `aggregate()` logic change take effect on a re-run for free.

- Mention offsets (STU-489): extraction persists `mention_spans_by_chapter` in
  `*_full.json` — one `{surface, start, end}` per occurrence (uncapped, unlike the
  3-per-chapter context cap), character offsets into the chapter content saved to
  `chapters.json`. `Registry.from_artifacts` rebuilds one `Mention` per span with
  non-`None` `start`/`end` (`Mention.window(chapter_text)` extracts a centered
  context window); artifacts without the field degrade to the legacy
  one-Mention-per-context-sentence rebuild with `None` offsets. `write_registry.py`
  unwraps the per-type wrapper key (`persons_full`, …) when reading full files —
  before STU-489 it didn't, so real-run registries carried no mentions at all.

- Multi-tome (STU-485): `write_registry.py` accumulates each tome's registry into the
  series registry `library/<author>/<series>/registry.json` (`Registry.accumulate`,
  decisions `strategy="series_accumulation"`, delta in `processing_output/<slug>/registry_delta.json`).
  `entity_clustering.py` and `alias_resolution.py` seed tome N's resolution from it
  (`Registry.load_seed_table`) — absent/unreadable series registry degrades to unseeded.
  Re-running a tome replaces its mention contribution (idempotent); prior tomes are never re-resolved.

- Series orchestration (STU-487): `make run-series SERIES=library/<author>/<series>`
  runs every tome under `books/` in reading order, one `studio run wiki-full` per
  tome (STU-457). Tome order comes from the numeric filename prefix
  (`wiki_creator/series.py`, reuses `tome_labels.tome_number` — `04.5_` sorts
  between `04_` and `05_`; non-numbered tomes sort last). No series manifest.
  Accumulation/seeding are already wired per-tome (write-registry accumulates,
  clustering/alias seed from the series registry), so series mode is a pure
  sequential loop — each tome must finish before the next seeds from it.

- **The series merge canonicalizes what `Registry.accumulate` could not (STU-719).**
  Accumulation joined tome N on `normalize_name` (case + accents only, until
  STU-742 below), which is enough inside a book and not across them: on Oz it left
  `Saw-Horse`/`Sawhorse`,
  `Tik-tok`/`Tiktok`, `BILLINA`, `THE shaggy man` as separate series records, bare
  role titles (`King`, `Queen`, …) as standalone characters, and 136 dead links in
  `output/_series/`. `wiki_creator/canonicalize.py` owns the stricter key —
  `canonical_key` also folds spacing, punctuation and a leading article,
  `preferred_display_name` picks the reader-facing spelling of a group,
  `is_generic_role_name` names a role that is a different referent in every tome.
  Three consequences to know:
  * **Vocabulary is what limits the role drop.** The lang pack's `role_words`
    catches `King`/`Queen`/`Prince`/`Princess`/`Captain`/`Champion`; `Sorcerer`,
    `Chief Steward`, `Keeper of the Wicket` need a reader to declare them in the
    book YAML `classification.role_words`, which *extends* the pack here (in
    `entity_classification` it replaces it — a deliberate difference).
    `is_generic_role_name` is stricter than alias-resolution's head-noun rule on
    purpose: that rule matches `Nome King`, and dropping him would be worse than
    keeping `Guardian`.
  * **A drop or a merge is a retarget, never a red link.** `series.link_targets`
    maps every surface any tome could have linked to the surviving page title (or
    `""` for a dropped one), and `series_export` retargets the whole page body
    through it (`wikilinks.retarget_links` — the tome's own wording survives as the
    link label, `[[Tin Woodman|Nick Chopper]]`). Measured on the committed Oz
    output: 136 dead links → 0, Dorothy's relationship index 40 lines → 31.
  * **Series notability is max-across-tomes, not latest-wins.** `reconcile_status`
    stays latest-wins (dead stays dead); `reconcile_importance` does not — reading
    book 6 as the verdict dropped the Scarecrow, Tin Woodman, Ozma and the Wizard
    out of the Oz hub's main characters. Cowardly Lion is still absent after the
    fix: he is `secondary` in *every* tome, an upstream tiering call, not a merge bug.
  STU-724 then unified two of the three role-title/honorific detectors into this
  same module — `alias_resolution._is_pure_title` became `is_bare_role`, and
  `_leading_role` reads the key. `entity_classification._is_role_entity_name`
  stands: it answers a different question (is this entity a *role entity* at
  typing time) and reads regex `role_patterns`, not a key. Left standing too: the
  semantic short-forms no normalization key can fold (`Polly`/`Polychrome`,
  `Tiger`/`Hungry Tiger`, `City of Emeralds`/`Emerald City`).

- Collation (STU-511): a tier can trade its dedicated pages for one collective
  page, or none at all. Book YAML `generation.collation.<tier>.mode` =
  `dedicated` (default, pre-STU-511 behavior) | `collective` | `drop`, with
  `promote_if.appears_in_event_salience_above: N` keeping an entity dedicated
  when it takes part in an event more salient than `N` (participants **or**
  places, matching `events_for_entity`). `wiki_preparation.py` partitions right
  after identity binding — collated entities never reach a batch, so they cost
  no LLM call — and writes one deterministic `COLLATION` page per entity type to
  `processing_output/<slug>/collation_pages.json` (rewritten every run, deleted
  when empty, so flipping back to `dedicated` can't resurrect stale pages).
  Entries are name + aliases + mention/chapter counts, zero LLM; prose entries
  are a possible fast-follow. `assemble_wiki_pages.py` appends the pages,
  `wiki_export.py` renders them at the wiki root body-only (like `SYNOPSIS`) and
  `main_page_content` links them under Navigation — they carry no category, so
  that link is their only entry point. Titles come from
  `export.categories.labels.{minor_persons,minor_locations,minor_organizations,minor_other}`.
  Pure logic in `wiki_creator/collation.py`; `COLLATION` is declared in
  `templates/base.yaml`, the STU-504 page-type vocabulary.

- `export.index.{principals_shown, places_shown}` sizes the Main_Page showcase
  lists (STU-511, was `[:8]`/`[:5]` hardcoded in `export_helpers.py`). `0` empties
  a section; absent/negative/unparseable falls back to the 8/5 defaults.

- The co-occurrence window is the chapter's (STU-536): `build_cooccurrence_graph`
  takes `chapters` (the text) and slides over `split_sentences(text)`, so
  `_MAX_DIRECT_INTERACTION_GAP` means what its name says. It used to take
  `mentions_by_entity` and stitch a per-chapter list by iterating that dict —
  each entity's ≤3 context sentences, entity block after entity block. Sentence
  *i* and *i+1* were then two different entities' samples, pages apart (median
  4151 chars on Eragon; 7% were really adjacent prose), and since the entity
  order decided adjacency, it decided the graph: shuffling the roster moved
  28–33% of it (`research/relation-eval/diagnose_baseline.py`, now 0% by
  construction, pinned by `test_graph_does_not_depend_on_entity_order`). Against
  a 109-pair gold on Eragon the fix took detection F1 0.200 → 0.507, almost all
  of it precision (0.122 → 0.415) — level with the GLiREL that STU-467 was
  considering buying, which is why STU-536 blocked it: a third of the baseline's
  output was iteration-order noise, so beating it proved nothing.
  Two consequences. (1) **Coref only starts working here now.** It attributes a
  pronoun sentence to an entity, but the graph read the *sentence text* and
  matched names by regex, so an attributed sentence carried no name and only ever
  padded the pool — the attribution was never read. It is now the optional
  `mentions_by_entity` presence index: a listed sentence counts the entity
  present but yields no context (no name to quote). It matches by string, so the
  stage speaks one splitter — `split_sentences` and coref's
  `_find_sentence_containing` share `_sentence_spans`.
  (2) **The splitter is a blank sentencizer**, not the book's spaCy model: punct
  rules only, no model to install, so `make golden` stays hermetic (~4s for
  Eragon's 900k chars). It costs some boundary quality — a chapter title glues to
  the first sentence, a closing quote starts the next one — which is why contexts
  moved in the goldens.

- A chapter's number is its position (STU-546): `event_layer._chapter_numbers`
  numbers the ordered `chapter_summaries` 1..N. It used to regex the number out
  of the chapter's own text (`^(?:chapter\s+|c\.?h?\.?\s*)(\d+)`), which demands
  the book print `Chapter 12` — **1 of the 6 cached books does**. Narnia words
  them (`CHAPTER ONE`), le-jeu-de-lange writes `1. Un écrivain…`, and **Eragon
  prints no chapter number at all** (`DISCOVERY`, `PALANCAR VALLEY`), so a word
  numeral branch — the obvious fix — buys Narnia and nothing else. The number was
  never in the prose to recover: `parse_epub` emits an ordered list and
  `section_filter` tags the front matter, so position is the only universal
  source, and it *is* the printed number on both books that had one (Narnia 1-17,
  throne-of-glass 1-55, byte-identical 447 events). Narnia went 0 → 136.
  The failure was total and silent — no `event_pages.json`, no synopsis events,
  no participant-importance signal — because `build_events` returned `[]` and
  every downstream stage reads "no events" as an answer; it now warns when
  summaries produced none.
  Two consequences. (1) **A prologue takes number 1**, so a prologue book's
  numbers sit one below the printed ones — deliberate (a `prologue` word list is
  the same shape as the bug being closed) and it regresses nothing, since those
  books built zero events. (2) **The `chapter_id` fallback is deleted, not
  fixed**: a section id numbers spine items, so Narnia's `bookcontent2_0` is
  chapter *one* — it would have renumbered every chapter had it ever matched.
  `chapters.chapter_number` (first digit run) carries the same id hazard for its
  own callers; out of scope here.
  The `key_moments` path keeps its marker regex but the number must now name a
  real chapter of the book. The marker is the classifier's guess — it is handed
  chapter *ids* in `relationships.json`, so it prefixes `ch16:` on
  throne-of-glass and the chapter *title* (`EDMUND AND THE WARDROBE:`) on Narnia,
  and **43 of ~50 resolve on neither book**. That path is low-yield by
  construction and is not what fixes Narnia; matching markers against titles is a
  separate ticket.

- The number is assigned once, in `section_filter` (STU-550): `chapters.number_chapters`
  stamps `chapter_number` on each narrative chapter right after the front-matter
  verdict — the only place both the reading order and that verdict are known. It
  reaches `epub_data.json`, and `chapter_number_index` (ids **and** titles, since
  `chapter_summaries` is title-keyed on some books) resolves a reference to it.
  This closes STU-546's shape in the two places it was still live.
  **`sorted(context_by_chapter)` was sorting section ids as strings, not chapters**
  — `bookcontent10_0` before `bookcontent2_0`. Above
  `chapter_summary_max_chapters_per_entity` (8) chapters per entity, i.e. exactly
  the principals, the truncation then kept the lexicographic middle: Lucy's page was
  written from Narnia's chapters 9-16, never the wardrobe. Whether it fired was
  decided by the publisher's zero-padding (throne-of-glass `C01.xhtml` is padded and
  is the book we look at, so it was invisible), and nothing warned — the prompt
  looked full.
  **The bundle is the boundary.** `wiki_preparation` resolves every chapter
  reference it emits (`relationships[].chapters`, the new `context_chapters`,
  `chapter_summary_context[].revealed_at_chapter`), so `provenance`,
  `spoiler_blocks` and `generate_wiki_pages` read numbers and no longer call
  `chapter_number` at all. That is what makes the STU-492 gate honest: it compares
  the book YAML's `collapse_after_chapter: N` — set by someone who read the novel
  and means "chapter 20" — against a number in the same unit, where `x101.xhtml`
  used to yield 101. Latent (no book sets the key today), but a config key silently
  in a different unit than the code is the defect.
  **An unresolvable reference warns and is dropped**, never numbered by whatever
  digits it carries — `resolve_chapter_number` is the whole point, and falling back
  to digits is the bug being closed. `chapters.chapter_number` survives for
  `entity_status`, which sorts snippets by id digits: digits are monotone with
  position on every book in the library, so that use is accidentally safe, like
  `generate_wiki_pages`' relation ordering was. `event_layer._chapter_numbers` also
  stays — it numbers the ordered summaries 1..N, which already *is* the position,
  and it is handed no chapter records to read the field off.

- Coref `workers` directly impact RAM usage (about 3 GB each). The only way to set it is the `--workers` flag: the book YAML has no `workers` key (STU-2260).

- Never add hardcoded word lists to scripts. All vocabulary belongs in `wiki_creator/cue_words/<lang>.json` (language-wide) or the book YAML `classification` section (book-specific). No script may define a fallback vocabulary constant — if a key is absent from cue_words, degrade gracefully to an empty collection.

- English is the default and the only language allowed in code. Nothing user-visible may be hardcoded in another language — no French (or any non-English) string literals in `.py`. Anything that needs translation is data, not code, and it lives in **one file per language**: `wiki_creator/templates/lang/<code>.yaml` for output strings (`labels`, `chrome`, `stubs`, `validator_errors`, `briefs`, `few_shot`, `category_defaults`, `relationship_labels`, `sub_role_labels`, `language_name`), `wiki_creator/cue_words/<code>.json` for detection vocabulary. It is read via helpers (`slot_label`, `section_brief`, `chrome_label`, `stub_message`, `validator_message`, `few_shot_example`, `language_name`, `entity_taxonomy.category_default`), all resolving through one chain — **requested language → `en` → raise** (STU-732). `en.yaml` is the reference pack and must hold every key; `tests/test_template_packs.py` fails on a gap in any shipped pack. `base.yaml` keeps structure only: prompt *scaffolding* (instructions, grounding labels, the classifier `description` criteria, `length_by_tier`) stays English regardless of output language, and only output-anchoring content (section titles, briefs, few-shot, the write-in-`<language>` directive) and reader-facing chrome follow `output_language(book_config)` (STU-510).

- **`lang` is a required keyword argument, never a defaulted one (STU-734).** Every
  render/prompt helper that takes the output language declares `*, lang: str` (or
  `language: str`), so a call that forgets to thread it is a `TypeError` at the call
  site instead of a French page in an English wiki. `lang: str = "fr"` sat on ~35
  signatures across `spoiler_blocks`, `series_pages`/`series_hub`/`series_arc`,
  `collation`, `event_pages`, `export_helpers`, `editorial_stance`, `wiki_export`,
  `wiki_page_validator` and `generate_wiki_pages` (plus `GenerationConfig.language`),
  and the sweep is what found the callers that never passed it — the synopsis stage
  appended a French `## Références` to an English page, and `main_page_content` fell
  back to `"Personnages"`. Two "fr" defaults survive on purpose: `book_language()`
  (the documented historical default of this corpus) and the *input*-side
  `language` of `parse_epub`/`grounding`, which selects detection cue-words, not
  output strings.
  **The contamination check follows the output language too**: `check_language_fr`
  is `check_language_contamination`, and its markers come from every lang pack *but*
  `lang` (`lang.contamination_markers`). Hardcoding `en` as the contaminant meant an
  English book tripped `language_contamination` on the very markers its pages are
  made of — the check fired on exactly the pages it should pass. Only `en.json`
  declares `language_id_markers`, so an English wiki is a no-op and a French one is
  still compared against English.
  The gate is `tests/test_output_localization.py`: every reader-facing surface is
  rendered with `lang="en"` and searched for the strings `templates/lang/fr.yaml`
  declares (`chrome`/`labels`/`stubs`/`validator_errors`/`category_defaults`), so a
  new localized key is covered the day it lands and a string built in Python rather
  than read from its pack is caught the day someone writes it. It **asserts the
  harvest is non-empty** — the STU-732 pack split moved those groups out of
  `base.yaml` and a gate reading the old location passes vacuously, green and blind.
  `synopsis.build_synopsis_prompt` is the same defect one layer over, and it fell
  between two tickets: STU-733 de-Frenchified the `.studio/agents` prompts, this one
  is a Python prompt builder, so it kept ordering "encyclopedic French" and a
  `## Références` section while every sibling builder (`event_pages`, `series_arc`,
  `generate_wiki_pages`) already read `language_name(lang)`. It takes `lang` like the
  rest now, which busts the synopsis map-resume key by construction — the rendered
  prompt *is* the key.

- `tests/test_e2e_golden.py` chains all deterministic resolution stages on the fixture novella and compares every stage output to goldens in `tests/fixtures/e2e/golden/stages/`. Any intentional behavior change in those stages requires `make golden-update` and a review of the golden diff in the same PR. The extraction seed is committed (`golden/seed/`, regenerate with `gen_seed.py`); a `@requires_en_sm` test keeps it shape-compatible with real extraction in CI.

- Spoiler blocks (STU-492): `wiki_export.render_page` wraps chapter-gated sections
  in native `mw-collapsible` divs and injects a dated relationship index under the
  Relations section. Gating is per-section via `content_units.revealed_at_chapter`
  (the min-chapter provenance from STU-491), matched to headings by normalized
  title. Enabled only when the book YAML sets `generation.spoiler.collapse_after_chapter: N`
  — unset keeps output byte-identical (goldens safe). The relationship index uses
  language-neutral fields only (names, French `relationship_type`, chapter numbers);
  the classifier's English `evolution`/`key_moments` are never surfaced. The index
  injects only under an exactly-`Relations` heading (an LLM-drifted heading is
  silently skipped, same tolerance as collapsible gating). Pure logic in
  `wiki_creator/spoiler_blocks.py`; section→heading map in `wiki_creator/sections.py`.

- Subset test runs (STU-497): two independent axes make any feature cheap to exercise.
  (1) Chapters — `WIKI_MAX_CHAPTERS=N` caps extraction to the first N chapters
  (`parse_epub._env_max_chapters` → truncation, the single source of truth); every
  downstream stage just consumes the shrunk `chapters.json`/`splits.json`, so the
  whole pipeline runs in seconds. Front door: `make run ... MAX_CHAPTERS=N` (the
  Makefile `export`s `WIKI_MAX_CHAPTERS`, so every target honors it, and the env
  propagates through `studio run` into every stage). Unset = full run, no
  behavior change (goldens safe). (2) Entities — `generate_wiki_pages.py
  --entities NAME... [--force]` (STU-497/#110, `make generate-pages-entity ENTITY=...`)
  regenerates only a slice of pages without wiping the rest.

- Relation confidence is graded, not counted (STU-476): `confidence.py` used to
  read evidence *presence* — a type plus a verbatim quote was `explicit`, and the
  writer stated it as fact. Presence is not strength: Chaol is typed `amoureux`
  off "Their eyes met, and Chaol didn't hide his smile as she grinned at him",
  quoted word for word and indistinguishable from Dorian's intimate gesture. Only
  the classifier reads the excerpts, so **it** grades the tier; the vocabulary
  lives in `base.yaml#relationships.confidence` and travels with the payload like
  the STU-477 type vocabulary, injected in `_run_studio_classifier_item` — the one
  point both callers cross. `TIER_ORDER` stays in `confidence.py`, not on
  base.yaml's key order: it decides what over-grading *is*. Two rules are
  load-bearing. (1) **The floor no grade may lift**: an ungrounded type is
  `inferred` whatever it claims, so the STU-476 grade can only ever *lower*
  what the pre-existing grounding check already allowed. Absent grade (pre-STU-476
  artifacts) keeps the old presence reading. (2) **Grade the sentence, not the
  type you believe in** — the prompt says so and the eval scores it: gold pairs
  carry `max_confidence` and `score_confidence` reports the over-graded rate
  (`--max-overgraded` gates CI). Under-grading is deliberately not an error — it
  costs hedged prose; over-grading reaches the reader as a fact. Only 2 of the 10
  typed fixture pairs have power on that axis, and that is the corpus: weakening
  an excerpt to make the metric bite would score the classifier against fiction.
  Requiring `evidence` when `relationship_type != null` was already enforced by
  `scripts/relationship_classifier_validator.py` (the ticket's 57%-absent stat is
  run 18, pre-STU-495/496); STU-476 only added the grade rule beside it.

- Book-specific relationship types (STU-472): the book YAML
  `classification.relationship_types` (`name` + `description`) is **appended** to
  `base.yaml#relationships.enum`; absent ⇒ the generic vocabulary alone, unchanged.
  The bonds that define a world are exactly the ones a generic enum cannot name —
  the Rider–dragon link flattened to `ally`, carranam to `other`. Declared on the 6
  `inheritance` tomes; every other book is untouched. Three things are load-bearing.
  (1) **The name is the label** — a book type carries no `labels` map and no
  token/label split. A book declares one `output_language` and its YAML is written
  by someone who read the novel, so `name: lien de Dragonnier` is both what the
  classifier returns and what the page prints. The ticket's `lien_dragonnier` +
  rendered-label shape was dropped: it buys a config axis nobody needs.
  (2) **A book type must cross three gates, not one.** The ticket names only prompt
  injection. `relationship_classifier_validator` rejected any type outside
  `relationship_tokens()`, so an injected book type would have been *validated
  against a table that never heard of this book* — RALPH would retry it to death.
  It now reads the vocabulary out of the **payload** (`allowed_types`), i.e. judges
  the answer against the question we actually asked; no payload vocabulary (pre-472
  artifact, offline caller) falls back to the generic enum. The third gate is
  rendering (`canonical_relationship`/`relationship_label` take `book_config`).
  (3) **An incomplete or shadowing entry raises**, it does not degrade — a type the
  config declares and the pipeline silently drops is the STU-470 shape.
  STU-477 is why this was cheap: the vocabulary already travelled in the payload
  with per-type criteria, so the agent prompt needed **no edit at all**.

- `antagonist` is now `enemy` (STU-472): a relationship type must be a word a reader
  would use. *Antagonist* is narratology — a role defined toward THE protagonist —
  so `Cain.wiki` typing `[[Captain Westfall]] — antagoniste` on the sole grounds that
  both are in the tournament claims Cain heads his own novel. It also made the term a
  catch-all for "neither friend, family nor lover", which is what the audit caught.
  `legacy: [antagoniste, antagonist]` keeps artifacts already on disk rendering — in
  the new word. **`ally` was checked and kept**: an ally is defined by a shared goal,
  not by a story-structure role, and readers do say it; its STU-477 criterion already
  names the concrete test (shared goal + mutual trust), with `wary_alliance` for
  cooperation without trust. Goldens unaffected — relationship typing is an LLM stage,
  outside the golden path by construction.

- Untyped relations never render (STU-501): a relationship with no usable
  `relationship_type` is **omitted** from every reader-facing surface — the dated
  relationship index, per-relation prose, and the writer prompt. No neutral
  placeholder, no metric name. "Usable" is decided in one place,
  `wiki_creator/relationship_types.usable_relationship_type`, which rejects `None`,
  empty, and the sentinel strings `null`/`none` (the classifier can emit JSON null
  as a literal string, and previously the writer prompt filled the gap with the raw
  co-occurrence metric label, which the LLM then echoed verbatim). All render sites
  route through this helper (`spoiler_blocks`, `provenance.relation_units`,
  `confidence`, `generate_wiki_pages` prompt builders). This is a rendering fix,
  independent of classification correctness (STU-495/476).
  That "all render sites" claim was false on one path until STU-528:
  `character_graph.indirect_relationships` built `path_edge_types` with its own
  `or "co-occurrence"` fallback, so the metric label reached the writer prompt
  (`path: friend → co-occurrence`) for every indirect relation with an untyped hop.
  It routes through the helper now, and an untyped hop **drops the whole indirect
  relation**, not just the hop — a path is nothing but its edge types, so a hole
  leaves the LLM to fill it. The target itself isn't dropped: the next fully-typed
  simple path to it is used if there is one.

- A Studio failure is not a decline (STU-562): a pair the classifier never judged
  — a subprocess timeout, an unrecoverable stdout — used to be appended untyped
  with a `[WARN]` nobody reads, so STU-501 omitted it exactly as it omits a pair
  the model *did* read and decline. Both were `relationship_type: null`, and the
  artifact recorded no difference: the next person measuring the graph could not
  tell loss-with-judgment from loss-with-none-behind-it. Two halves.
  (1) **Retry.** A *transient* failure re-runs on the next pass. Since STU-589
  moved the classify loop into the engine (`classify-relationships` `map` stage,
  `resume: true`, `on_item_failure: collect-all`), the retry is the engine's: a
  successful item caches, a failed item is **never cached**, so a re-run retries
  exactly the ones that failed — and RALPH (`max_attempts: 3`) still retries an
  off-schema *agent output* inside each child run. The old per-pair subprocess
  retry (`_run_studio_classifier_item`, retrying `studio_run_timeout` /
  `studio_run_failed` / `studio_run_output_missing` once, `studio_cli_missing`
  terminal) is gone from the production path — it survives only as the one-off
  dispatcher the offline eval (`eval_relationship_classifier.py`) still calls. If
  the whole `studio run classify-relationships` fails, every classifiable pair is
  stamped so the artifact still ships and the re-run retries them all. (2)
  **Mark.** A pair that still fails is stamped `classification_error` (an optional
  `Relationship` field), so the artifact distinguishes it from a decline — the
  engine's resume already re-runs the uncached failures, and the old
  `_load_done_keys` that dropped a stamped pair from the script's own resume keys
  is retired with the script-side resume it served. The field is `null` on every
  declined and typed pair, so it changes no reader surface (STU-501 still omits
  the untyped pair) and no golden (relationship typing is an LLM stage, off the
  golden path). Related: `stats.classified` is vestigial (STU-563) — the counter
  that would have surfaced this reads 0 on every real run.

- The character graph is built after typing, not before (STU-575):
  `build_character_graph.py` is a **wiki-preparation stage**, running after
  `discover-relationships`/`classify-relationships`, and reads
  `relationships_classified.json` (falling back to
  `relationships_discovered.json`). It used to be a `wiki-resolution` stage
  reading `entity-classification`'s relationships — which are the co-occurrence
  graph, because typing happens one pipeline later — so **every edge it ever
  built carried `relationship_type: null`** (78/78 on Narnia). `wiki_preparation`
  reads that graph back and `indirect_relationships` drops any path with an
  untyped hop (STU-528), so the feature returned `[]` on every book in the
  library and nothing said so: an empty list is a legal answer. Ordering is the
  whole fix — 0 typed edges of 78 → 18 of 18, indirect relations 0 → 3.
  **`merge_book` never merged the typed fields**, so a graph already on disk kept
  its `null` forever and the move alone would never have reached an existing
  artifact; it now fills a type only when the edge has none, since a type already
  there is an earlier tome's verdict. **No typed source writes nothing** and
  warns, leaving the artifacts intact — rebuilding the untyped graph is the state
  this exists to end (STU-470's rule: a silent degradation is the bug).
  The stage left the golden chain because its input is an LLM artifact and the
  chain is LLM-free by construction, so its Studio contract went with it and the
  script calls `character_graph_errors` itself — deleting a stage must not delete
  its validation (STU-590).
  **A typed artifact older than the roster is refused whole (STU-602).** Narnia
  showed 18 of 32 discovered pairs reaching the graph, and the ticket read that as
  `discover_relationships` (roster from `registry.json`) disagreeing with the graph
  (gate on `entities_classified.json`) about who is a character. **The two artifacts
  agree exactly** — identical PERSON sets, 19 each — and `build_roster` does filter
  to PERSON while `valid_relations` hard-gates every emitted name against it, so an
  off-roster name cannot be written in the first place. `relationships_discovered.json`
  was simply two days older than the registry: it was discovered when the roster still
  carried the STU-541/585 Beaver remarriage (`Beavers` PERSON, since retyped FACTION)
  and canonical `Witch` (since `WITCH`), both of which a re-resolution had fixed. 8 of
  the 14 drops are the rename alone; the other 6 are `Beavers`, correctly gone.
  The votes cache is keyed on the roster and self-heals, so a full run
  re-runs discovery — but the **output** carried no key, so a reader consumed a
  roster-mismatched artifact and lost it one edge at a time behind a per-edge stderr
  line. It needs no new field: `RelationshipBundle.entities` already records the
  roster discovery ran against (and `classify_relationships` passes it through), so
  `build_character_graph` compares it to the classified PERSON set and **writes
  nothing, naming the drifted names**, rather than building a graph from the
  survivors. Same rule as STU-560, one artifact over: a cache is keyed on the inputs
  that produced it. A partial build is what let a stale artifact be mistaken for a
  design flaw.

- Editorial stance (STU-507): whether pages speak from inside the fiction is
  **declared** in the book YAML (`generation.editorial_stance`), not inherited
  from anti-hallucination prompting. `wiki_creator/editorial_stance.py` holds the
  vocabulary (`mode: in_universe | out_of_universe | hybrid`,
  `hybrid_exceptions`, `expose_pipeline_metadata`, `expose_importance_tier`,
  `forbid_author_mentions`); an unknown mode or exception key raises rather than
  degrading — a silently wrong posture is the bug this closes. Grounding and
  stance are two separate prompt blocks: `GROUNDING_BLOCK` (unconditional, "the
  excerpts are the only truth") and `EditorialStance.prompt_block(sections)`
  (posture only), so switching to `out_of_universe` cannot weaken grounding. The
  four out-of-universe surfaces are each gated by one key: `## Références` and
  `## Rôle dans le récit` via `allows_section` (filtered in `generation_profile`,
  so the section is never generated *and* never mentioned in the prompt), the
  Main_Page `== Statistiques ==` block via `expose_pipeline_metadata`, and the
  importance-tier categories via `expose_importance_tier` (both threaded from
  `wiki_export.main`). Defaults reproduce the pre-STU-507 posture (hybrid, both
  exceptions, metadata and tier exposed) — an unconfigured book is unchanged.
  Inter-page tone coherence is not contractable per page (INV-08); it belongs to
  the consolidation pass (STU-508).


- Editorial register (STU-644): the **voice/tone** of generated prose is declared
  per book in `generation.register` (free text, `wiki_creator/register.py`), a
  *form* axis distinct from STU-507's stance (*who* narrates) and from grounding
  (*invent nothing*, unconditional). It is the clause that follows "Write in
  encyclopedic <language>." in the writer prompt — default `Neutral, precise,
  factual.` (an unconfigured book is byte-identical), or e.g. a whimsical/nonsense
  voice for *Alice*, gothic for *Notre-Dame de Paris*. The register shapes word
  choice and rhythm only; every anti-hallucination rule stays in place, so it can
  never license inventing a fact. A present-but-empty/non-string value **raises**
  (a silently ignored register is the STU-470 shape). Applied to all three prose
  surfaces from one helper — entity pages (`build_prompt`), the book synopsis
  (`build_synopsis_prompt`) and event pages (`build_event_prompt`) — each reading
  `register_clause(book_cfg)` where `book_cfg` is already in hand. The value rides
  in `generation_cfg` (entity fingerprint) and in each surface's rendered `prompt`
  (map-resume item key), so a register edit busts the caches by construction — no
  fingerprint change. Whether a register clause actually improves the editorial
  read is a live-LLM judgment (claude:local), not a golden.


- Editorial-stance consolidation (STU-508): a single post-generation pass
  (`consolidate_editorial_stance.py`, the last generation stage of
  `pages-export`; `make consolidate-stance`) scans every generated page
  (`wiki_pages`/`book_synopsis`/`event_pages`/`collation_pages`, `_failed`
  skipped) for register that contradicts the declared `editorial_stance.mode`
  (STU-507) and writes an advisory drift report to
  `processing_output/<slug>/editorial_stance_report.json` plus a readable
  stderr summary (page → deviation → short quote, not just a score). **Advisory
  only** — `status: non_binary_advisory`, never fails the run (INV-08: tone is
  not per-page contractable). Deterministic, **zero LLM** — the Fable frugality
  constraint (one pass, not a verifier per page) holds by construction; marker
  vocabulary lives in `cue_words/<lang>.json` (`editorial_stance_markers`, three
  buckets: `meta_narrative`/`reader_address`/`author`), absent → no findings.
  Detection is tied to stance semantics, not heuristic: `meta_narrative` +
  `reader_address` are flagged by the in-universe rule (everywhere in
  `in_universe`; outside the hybrid exception sections in `hybrid` — matched by
  localized heading via `slot_label`; never in `out_of_universe`), `author`
  whenever `forbid_author_mentions` regardless of mode/section. Pure logic in
  `wiki_creator/consolidation.py`.

- Canon policy (STU-512): `library/<author>/<series>/canon.yaml` declares which
  source is authoritative for a series — `primary_source`, a `sources` list
  (`id`/`type`/`path`/`book`/`authority`), `conflict_resolution` (`strategy`:
  `highest_authority` | `primary_wins` | `flag_for_review`; `on_unresolved`:
  `flag` | `fail`) and `cross_tome.later_tome_overrides`. Pure logic in
  `wiki_creator/canon.py`. Two real consumers: `parse_epub.py` resolves which
  file it reads via `resolve_book_source`, and `write_registry.py` passes
  `later_tome_overrides` into `Registry.accumulate` (the only pre-existing
  cross-tome arbitration point — an `entity_type` disagreement between tomes,
  previously hardcoded to "earlier tome wins"). Since STU-2314 the record keeps
  each tome's latest type (`book_types`) and the majority wins, so a re-run tome
  corrects its own past vote, and abstains on a record it no longer holds; the policy now only breaks a tie. Both consumers are pinned by a
  wiring test (`test_parse_epub_reads_the_source_the_canon_declares`,
  `test_write_registry_cross_tome_override_follows_canon`) — unwire either and a
  test fails; without them the whole feature was deletable with the suite green.
  A source binds to a tome via `book:`, defaulting to the filename stem. The book
  YAML's `file_path` stays the identity anchor (it derives every output path);
  canon only decides which bytes are read.
  **No policy degrades, a broken policy fails**: absent/empty `canon.yaml`, or a
  book the canon doesn't declare, reads `file_path` as before (warning on the
  latter); a `canon.yaml` that exists but is malformed raises, because silently
  ignoring a broken authority file would read a source nobody vouched for.
  The two halves have very different reach. **Source** arbitration
  (`strategy`/`on_unresolved`/`authority`) is unreachable in production —
  `resolve_source` returns early at one candidate, and one EPUB per tome means
  there is never a second. Deliberate: the rule is written down **before**
  `scrape_fandom.py` (a second source of truth on the same content, currently
  LoRA-dataset only) is wired into generation, per STU-512's acceptance criteria.
  **Cross-tome** arbitration is one `canon.yaml` away from live: `inheritance`
  (6 tomes) and `hollow_star_saga` (4) already accumulate via `make run-series`,
  and only `throne-of-glass` (1 tome, where cross-tome can never fire) declares a
  canon today. `later_tome_overrides` is a boolean; STU-488 (the real consumer)
  wants "trace both with provenance rather than overwrite", so it will need to
  widen to an enum.

- Unified entity taxonomy (STU-505): `base.yaml#entity_types` is the single
  authority for the type vocabulary AND its routing. Each type declares
  `ner_labels` (the stock+custom NER labels it absorbs) and an `export` block
  (`subdir`, `full_key`, `infobox_template`, `category_key`,
  `importance_categories`, `tome_label_key`; its default category label moved to
  the template packs' `category_defaults` in STU-732) — the data the
  five old Python tables (`types.py` Literal, `entity_extraction.LABEL_TO_TYPE`,
  `export_helpers._INFOBOX_TEMPLATES`, `wiki_export._SUBDIR`,
  `md2wiki._TEMPLATE_NAMES`) encoded separately. All consumers read it via
  `wiki_creator/entity_taxonomy.py`; adding a type is a `base.yaml` edit, no
  `.py` touched. `FACTION` is first-order now (`ner_labels: [FACTION]`) — the
  extractor no longer retags it to `ORG`. `types.ENTITY_TYPE` is a plain `str`;
  `FROZEN_ENTITY_TYPES` is a snapshot checked against `base.yaml` at import
  (`_assert_taxonomy_in_sync` raises on drift). `entity_taxonomy.resolution_types()`
  (NER types + `OTHER`) drives every per-type bucket — `Splits.by_type` is a
  dict keyed by it (was five named fields), so `splits.json`/`split-clusters`
  output nests clusters under `by_type`. `SYNOPSIS`/`COLLATION` stay declared as
  generation-only pseudo-types (no `ner_labels`, never enter resolution). The
  STU-504 `entity-type-declared` validator reads the same keys, so a run using a
  type absent from `base.yaml` fails. Mention-count refinement in
  `entity_classification.get_total_mentions` still threads only PERSON/PLACE/ORG/
  EVENT full-registries; a FACTION entity's counts come from the surface index,
  not its `*_full.json` — a possible fast-follow.

- The infobox template is generated, not hand-kept (STU-729): `infobox_source` is
  gone from `base.yaml#entity_types.export`; `page_templates.render_infobox_source`
  builds the `<includeonly>` table from the type's `infobox` slot tokens (header =
  first token, one labelled row per remaining token, localized by `lang`). The bug
  it closes: the hand-kept template declared `{{{name}}}`/`{{{first_seen}}}` while
  the renderer emitted `nom=`/`apparition=`, so every infobox row — the character
  name included — rendered empty on the whole Oz run. Because the template's
  parameters ARE the slot tokens, the two vocabularies cannot drift. Two rules
  travel with it. (1) **Every infobox slot is pipeline-owned** (batch-bound or
  extracted-fact — none is `llm-prose`), so `_bind_batch_fields` drops any
  `infobox_fields` key the writer emitted that is not a declared token (`region`,
  `place_type`, the English `name`): it matches no template parameter and would
  render nowhere. (2) The deterministic builders emit only declared tokens —
  `event_pages` uses `nom` (not `name`) and its `participants`/`lieu`/`chapitre`/
  `issue` are EVENT slots; `infobox_relationships` emits the four PERSON buckets.
  `test_infobox_vocabulary.py` pins `render → tokens` equality and the subset. The
  inert `type` infobox token (never filled for any type) was removed rather than
  rendered as a permanently-empty row.
  **This absorbs STU-730's `infobox_rows`.** That ticket landed first and fixed the
  *labels* (the template stored one hardcoded French literal per type, so an English
  wiki read `Décès`) by replacing the wikitext string with a hand-kept ordered row
  list built against the localized `labels` map. It deliberately left the parameter
  names alone ("rendered pages are byte-identical"), which is the half STU-729 is
  about — so `infobox_rows` arrived carrying `{header: name}`, `param: first_seen`,
  `occupation`, `residents`, and a second hand-kept vocabulary that can drift from
  the `infobox:` slots exactly as the string did. Deriving the rows from the slot
  tokens keeps STU-730's localization (each row label is `slot_label(token, lang)`)
  and deletes the drift surface, so `infobox_rows` is gone with `infobox_source`.
  STU-730's "an `en` template ships no French label" tests moved to
  `test_infobox_vocabulary.py` — the property is now the generator's and must stay.

- One normalization key, owned by the registry (STU-724): `wiki_creator/canonicalize.py`.
  Casing, spacing, punctuation and leading articles were folded independently at
  every site that needed them, and forgotten at the next — STU-636 folded
  `Queen`/`The Queen` on a roster and STU-719 met the same pair at series scope;
  STU-541's honorific rule lived in alias-resolution and STU-585 found clustering
  remarrying the Beavers one stage upstream. Three sites read the module:
  `entity_clustering.tokenize_name`/`extract_leading_titles`, `alias_resolution`'s
  `_leading_role`/`_role_remainder`/`is_bare_role` (the old `_is_pure_title`), and
  `series` (STU-719's half, above — `group_records`, `link_targets`, the vocabulary
  read off the first tome).
  **Two keys, because two questions.** `canonical_key` answers *same name* — it
  strips a leading article, which carries no referent, and **keeps an honorific,
  which discriminates one** (`Mr Beaver` ≠ `Mrs Beaver`). `canonical_tokens`
  answers *comparable names* — it strips whatever the caller declares strippable
  (titles, honorifics, articles), which is what lets `Mr Tumnus` still reach
  `Tumnus`. Neither ever strips the last token (STU-636).
  Punctuation is **dropped, not replaced by a space**, so `Saw-Horse` = `Sawhorse`
  and `Tik-tok` = `Tiktok` (STU-719's Oz duplicates). **Word boundaries survive**,
  which is what lets the same key double as the token-run form alias-resolution
  matches on; the cost is that a word split (`Tinwoodman` / `Tin Woodman`) stays
  two keys — unobserved in the library, and the conservative direction on a merge
  (STU-538/549). STU-719's key removed spaces too; every one of its cases passes
  unchanged under this one. Vocabulary is folded on both
  sides (`fold_vocabulary`), so the cue word `m.` matches the token `M.` writes —
  which is why STU-585's "the apparent `mr.`/`mr` duplication is load-bearing" no
  longer holds for *matching*: both forms fold to `mr`. The data was left alone.
  **Two role predicates, because two questions.** `is_bare_role` is
  alias-resolution's head-noun rule inside a book (`Crown Prince` is a title);
  `is_generic_role_name` (STU-719) is the stricter cross-tome test — *every*
  content token must be a role, so `Nome King` survives the series drop.
  **Not built: a registry-side short-form fold** (`the Rabbit` → `White Rabbit`).
  STU-714 measured that `should_cluster_tokens`' subset branch already does it —
  declaring `Rabbit` in the gazetteer was the whole fix — so writing a second one
  in the registry is the defect this ticket closes, not the fix.
  **Not swept.** The key is unit-tested and the goldens are byte-identical, but no
  live run over `library/` has measured whether it over-merges (STU-543's norm).


- The registry's own matching reads that key too (STU-742): `Registry.match_key`
  is `canonical_key(alias, self.articles)`, and `seed_table` / `accumulate` /
  `retired_seed_aliases` all join on it. STU-724 wired the three sites it scoped
  and left this one, so a tome contributing `The Queen`, `BILLINA` or `Saw-Horse`
  did not match the series record `Queen` / `Billina` / `Sawhorse` and
  accumulation added a **second** `EntityRecord` — STU-719's defect 1, one layer
  upstream of where STU-719 puts its fix.
  **`articles` is a `Registry` attribute set at construction**, the way `policy`
  already is (STU-506), because the key strips a determiner and determiners are
  language data the registry has no way to know. It defaults to empty, and that
  default is not a degradation to nothing: punctuation, spacing, case and accents
  still fold, so only the article class needs a caller that knows the book
  (`write_registry` reads `book_language(ctx)`; `entity_clustering` and
  `alias_resolution` pass the same determiners into `load_seed_table` **and** into
  their lookups — the table and its consumers must key alike or seeding silently
  stops matching).
  **A registry a past run already split is named, not folded.** Accumulation
  matches an *incoming* record against existing ones and never re-joins two that
  are already on disk, so `library/<author>/<series>/registry.json` keeps its
  pre-STU-742 duplicates until it is regenerated (re-run `write-registry` per
  tome, or delete the series registry and re-accumulate — both are LLM-free).
  `_warn_pre_split_records` warns per duplicate pair on every accumulation
  instead: folding them here would be a merge nothing adjudicated, since their
  aliases, decisions and mentions were accumulated as separate identities.
  `series.group_records` stays for exactly that state.
  **Invariant-1 alias ownership is untouched** — `validate`/`lookup` are
  `casefold`-keyed on purpose and `_resolve_alias_collisions` buckets per type;
  widening the *matching* key is a separate decision from widening *ownership*.
  **Not swept**, same as STU-724: proving it does not over-merge needs the STU-543
  sweep over `library/` on real accumulated registries.

- The series seed skips two kinds of alias (STU-2276): a bare title
  (`is_bare_role`, article included), and an alias whose only source book is the
  tome being run, read off the record's mentions. A mention without a `book_id`
  supports nothing. `Registry.seed_table()` takes both filters as arguments and
  `accumulate` passes neither, so an existing record still matches. A PERSON
  cluster holding a proper name and a bare title is named by the proper one.

- A series canon confirms aliases (STU-2302): `canon.yaml`'s `aliases` maps a
  canonical name to its other names (Eragon's `Shadeslayer`, `Argetlam`), and
  `Registry.load_seed_table(confirmed=...)` seats them in every tome's seed after
  both STU-2276 filters, with or without a series registry. alias-resolution folds
  every PERSON naming a known alias of one series entity before its pairwise
  loop, which merges one candidate per entity: a tome with two known epithets kept
  the second as its own entity. A member joins only when it brings a known alias
  the group lacks, so same-surface duplicates stay apart.

- A bare rank is never one character (STU-2295): `extract_entities` hands each
  mention of a one-word rank (`masculine_ranks`/`feminine_ranks`, "the King") to
  the one PERSON surface carrying that rank ("Nome King", "Princess Langwidere")
  named in its paragraph, else in the nearest preceding paragraph of its chapter
  naming one. Two holders there drop the mention. No holder named before it in
  the chapter keeps it on the bare entry: the ticket's "no named holder in the
  book" would have dropped Dorothy and the Wizard's Mangaboo Princess, since
  Princess Ozma is named at the end of that book. A moved span is appended after
  the holder's own spans, so its contexts stay paired with its first spans.

- A bare MISC name can be a person (STU-2340): fr_core_news_lg labels most bare
  surnames MISC (Notre-Dame: "Gringoire" 300 times, "Phoebus" 180, "Quasimodo"
  129 beside 104 PER). `extract_entities` keeps a one-token MISC span as PERSON
  when it is the last word of a PERSON full name not after a name connector
  ("Pierre Gringoire", not "Olivier le Diable"), or one of its mentions reads as a
  person's (`_reads_person`: "monsieur Phoebus"). Its mentions join a PERSON of the
  same key, or retype a non-person homonym they outnumber. A first name does not
  count: "Noël Lescripvain" would keep every Christmas. Measured with no LLM:
  Gringoire 22 → 297 (+22 as "Pierre Gringoire"), Phoebus 0 → 179, Quasimodo
  75 → 165; Boule de Suif gains nothing, Voyage au centre de la Terre four real
  names (Saknussemm, Barnum, Bjarne, Turleson).
- Two French common nouns are stoplisted (STU-2346): fr_core_news_lg types
  "Seigneur" (God: "l'an du Seigneur") and "Marchandise" (the third estate)
  PER on Notre-Dame, and STU-2340's MISC mentions grew them (Seigneur 1 → 6,
  Marchandise 2 → 5). Both join `false_positive_words` in `fr.json`, beside the
  bare "monsieur"/"madame"; "Seigneur Jean" still passes. Measured with no LLM:
  Notre-Dame loses those two PERSONs and no other, Boule de Suif and Voyage au
  centre de la Terre are unchanged.
- Four bare French forms of address join them (STU-2349): "Monseigneur",
  "Sire", "Messieurs" and "Éminence" came out PERSON on Notre-Dame (7, 20, 7
  and 6 mentions). Each is a vocative, not a name: "Sire" is only ever said to
  Louis XI, but "Monseigneur" addresses Frollo and Tristan alike,
  and folding either into its addressee needs dialogue attribution. "Sire de
  Beaujeu" still passes. Measured with no
  LLM: Notre-Dame loses those four PERSONs and no other, Voyage au centre de la
  Terre loses "Messieurs" (4, Lidenbrock lecturing an imaginary audience),
  Boule de Suif is unchanged.
- A possessive before a stoplisted form of address is no name either
  (STU-2352): "Son Éminence" (the cardinal de Bourbon, 3 mentions) passed the
  single-word stoplist. `_is_valid_mention` drops a two-word mention made of a
  `possessive_determiners` entry and a `false_positive_words` one. "Sa Majesté"
  would need "majesté" stoplisted; no book has typed it PER yet.
  Measured with no LLM: Notre-Dame loses that PERSON and no other, Boule de
  Suif and Voyage au centre de la Terre are unchanged.
- A person cue joined by a hyphen is part of a name (STU-2347): the context
  retag counted "dame" in "Notre-Dame", so every bridge or field named beside
  the cathedral (Pont-au-Change, Pont-aux-Meuniers, Pré-aux-Clercs, Terrain)
  came out PERSON. Place cues keep plain word boundaries: excluding them too
  turned Dracula's Purfleet PERSON. The cathedral's "dame" was also the only
  thing keeping Esmeralda PERSON (the model labels her LOC on 53 of 60
  mentions), so the book now declares her in `ner.character_names`. Measured
  with no LLM: those four places and only junk under the mention floor change
  type on Notre-Dame; Boule de Suif, Dracula, Voyage and Journey are unchanged.
