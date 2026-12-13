# Ground truth: Cent ans de solitude

French translation by Claude and Carmen Durand. Every fact was checked by grep
against the parsed text (`epub_data.json`, chapters I to XX). The front matter
(title page, back cover, Albert Bensoussan's preface) is never a source: the
preface names Aracataca, which the novel never does.

This is the project's stress-test book. Seven generations reuse the same few
names, so the corpus exists mainly to catch **homonym merges**.

## Files

| File | Entities |
|---|---|
| `1_founders.json` | José Arcadio Buendia, Ursula, Melquiades, Prudencio Aguilar |
| `2_second_generation.json` | colonel Aureliano Buendia, José Arcadio, Amaranta, Rebecca, Pilar Ternera, Remedios Moscote |
| `3_third_generation.json` | Arcadio, Aureliano José, Sainte Sophie de la Piété |
| `4_fourth_generation.json` | Remedios-la-belle, José Arcadio le Second, Aureliano le Second, Fernanda, Petra Cotes |
| `5_last_generations.json` | Meme, Mauricio Babilonia, Amaranta Ursula, Aureliano Babilonia, Gaston, Nigromanta |
| `6_macondo_outsiders.json` | Pietro Crespi, Apolinar Moscote, Gerineldo Marquez, Moncada, Mr. Brown, père Nicanor, Visitacion |
| `7_places_and_organizations.json` | Macondo, Riohacha, compagnie bananière |
| `8_minor_and_offstage.json` | Francis Drake, Cataure, Nostradamus, Mr. Herbert |

38 entities. The book names many more people, most for one scene.

## What it is built to catch

- **Homonym merges.** Facts of one Aureliano, José Arcadio, Remedios or Amaranta
  on another's page: the colonel's thirty-two uprisings on Aureliano le Second,
  the Rome seminary on the first José Arcadio. These are
  `identity_confusion_forbidden` phrases.
- **Original or English names leaking in.** The model remembers the Spanish
  novel and its English translation: `Aureliano Segundo`, `Úrsula`, `Iguarán`,
  `Santa Sofía`, accented `Buendía`. This edition writes `Aureliano le Second`,
  `Ursula`, `Buendia`. They are `hallucination_signals`.
- **Wrong family links.** A family slot naming the wrong parent, for example
  Aureliano Babilonia as Fernanda's son (his mother is Meme). These are
  structured `forbidden_book1` relations.
- **Offstage names promoted to characters:** Francis Drake, Nostradamus.

## Deliberate choices

- **The later José Arcadio (Fernanda's son, sent to Rome) has no entry.** The
  text calls him only "José Arcadio" or "le petit José Arcadio", the same name
  as the first son, so no alias can tell them apart. Instead, the first son's
  entry forbids his facts (`devienne pape`, `doublons de quatre`,
  `fils de Fernanda del Carpio`). A page that merges them is caught. A correct
  page for the seminarian would bind to the first son's entry and look like a
  violation: read that page by hand.
- **The colonel's seventeen sons are left out.** Each one is called Aureliano
  with his mother's name and appears for a line or two. As aliases they would
  poison the lookup.
- **File order is load-bearing.** A page title equal to an alias binds to that
  entry, then to the longest alias inside the title (`wiki_creator/audit.py`).
  A bare title such as "Aureliano" falls back to the first entry whose alias
  contains it, in file order: the colonel. The 8 lint `WARN`s are these nested
  aliases (José Arcadio inside José Arcadio Buendia, Ursula inside Amaranta
  Ursula). They are intended, not bugs.
- **`Meme` is four characters** (lint `WARN`). It is what the text calls her;
  `Renata-Remedios` is her second alias.
- **A couple who were lovers but never married is never a forbidden "épousa"
  relation.** A structured check would fire on a correct `romance` slot (Petra
  Cotes on Aureliano le Second's page, Amaranta Ursula on Aureliano
  Babilonia's). Those false marriages stay as verbatim `identity_confusion_forbidden`
  phrases.

## Verified behaviour

No pipeline run exists for this book yet, so gate 1 (zero violations on a
clean run) has not run. The corpus is derived from the text alone: a missing
page is a coverage gap to report, not a corpus defect.

- Lint: `38 entities, 0 failures, 8 warnings` (all justified above).
- Gate 2: four poisoned pages (the Spanish name and the colonel's uprisings on
  Aureliano le Second, the seminarian's facts on the first José Arcadio, Fernanda
  as Aureliano Babilonia's mother, accented `Úrsula Iguarán`) give 7 violations.
  A clean control page in the same set, and three correct pages with lover and
  spouse slots, give 0.
