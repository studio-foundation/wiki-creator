# Coref recall on Alice (STU-770, 2026-12-10)

LingMessCoref on CPU, `en_core_web_lg`, transformers 4.57.6, fastcoref 2.1.6.

**The resolved text takes pronoun-only recall from 0/35 to 13/35, and 20 of the
57 passages it adds for characters other than Alice credit them with something
another character did.**

## Recall

| retrieval | without | with | with, coref uncapped |
|---|---|---|---|
| `select_passages`, status | 0/35 | 13/35 | 17/35 |
| `select_passages`, affiliation and species | 0/35 | 13/35 | 16/35 |
| `select_gap_passages` (relation reconciliation) | 0/35 | 9/35 | 12/35 |
| `search_chapters`, one query per name | 0/35 | 0/35 | 0/35 |

"Without" is 0 by construction: the gold keeps only paragraphs that do not name
the character. `search_chapters` returns one window per chapter, around the
first mention, so resolving later pronouns does not change its answer; no agent
uses it today.

## Where the missed facts go (status slot)

| step | capped | uncapped |
|---|---|---|
| past the 8000 characters coref reads in a chapter | 8 | 0 |
| dropped as a duplicate of another paragraph | 6 | 6 |
| not linked by coref | 5 | 5 |
| over the token budget (all Alice) | 3 | 7 |

The duplicate rule (STU-2018) compares a resolved paragraph's words with every
original mention paragraph of its chapter. It exists to drop a paragraph's own
rewritten copy, but it also drops short paragraphs built of common words: "How
fond the Duchess is of finding morals in things!" is lost to an unrelated
paragraph about the Duchess.

Alice fills her budget without coref. The resolved text swaps 20 of her original
passages for 13 rewritten ones.

## Are the added passages true?

Each passage added in the capped run was compared by hand with the book's own
paragraph. Alice's 13 were not judged.

| character | added | right | wrong | unclear | what went wrong |
|---|---|---|---|---|---|
| Duchess | 12 | 4 | 8 | | the Queen's name is overwritten with "the Duchess" for the end of chapter IX |
| Mouse | 10 | 3 | 7 | | the Dodo and its caucus-race become the Mouse's |
| White Rabbit | 4 | | 3 | 1 | becomes the "you" of the verses read at the trial |
| Cheshire Cat | 2 | | 2 | | becomes the Duchess's baby |
| Gryphon | 2 | 1 | | 1 | |
| Hatter | 9 | 9 | | | |
| King | 7 | 7 | | | |
| Caterpillar | 7 | 7 | | | |
| Queen, Knave, March Hare | 4 | 4 | | | |
| **total** | **57** | **35** | **20** | **2** | |

The resolver rewrites names as well as pronouns, so a bad link replaces the right
name with a wrong one. The quote gate accepts the result: `quote_surface`
includes the resolved text, so "Those whom the Duchess sentenced were taken into
custody by the soldiers" passes both `is_quoted` and `quote_names_entity`. The
book says the Queen.

The uncapped run adds more of both (103 passages). They were not all judged;
among them, a run of the Dormouse's tea-party lines goes to the Hatter.

## What this does not measure

- **The verdicts.** No model was run on these passages, so neither the facts a
  verdict gains nor the false ones it accepts are counted.
- **The slots.** Two gold facts bear on status (the Duchess's sentence and
  prison); none bears on affiliation or species.
- **Other books.** One short book with much unnamed dialogue and many
  characters called "it".

## Pronouns only (STU-2230, 2026-12-11)

Same model and versions, capped run, after the resolver stopped rewriting any
mention that is not a pronoun (STU-2241). Rebuilt under transformers 5.22.2 once
STU-2232 made LingMessCoref load there, `chapters_resolved.json` is byte-identical.

| retrieval | before | after |
|---|---|---|
| `select_passages`, status | 13/35 | 13/35 |
| `select_passages`, affiliation and species | 13/35 | 13/35 |
| `select_gap_passages` (relation reconciliation) | 9/35 | 8/35 |

| step (status slot) | before | after |
|---|---|---|
| past the 8000 characters coref reads in a chapter | 8 | 8 |
| dropped as a duplicate of another paragraph | 6 | 7 |
| not linked by coref | 5 | 5 |
| over the token budget (all Alice) | 3 | 2 |

The 3 facts stated through another noun were already counted as "not linked by
coref" before the change, so keeping nouns unrewritten costs no status hit.

No name is overwritten any more: across all 787 paragraphs, no character name
occurs fewer times in the resolved text than in the book's own paragraph.

| character | added | right | wrong | what went wrong |
|---|---|---|---|---|
| Duchess | 11 | 5 | 6 | the Queen's "she", "her" and "I" in chapter IX |
| Mouse | 9 | 3 | 6 | "it", "I" and "you" meaning the Dodo through the caucus-race (chapter III) |

Every wrong passage left is a pronoun resolved to the wrong cluster head. The
quote gate still accepts it ("Those whom the Duchess sentenced"), since the
pronoun is rewritten, just to the wrong name.

## Duplicates by paragraph index (STU-2231, 2026-12-11)

Same `chapters_resolved.json` as the section above. `_chapter_hits` no longer
drops a resolved paragraph whose words overlap any original mention paragraph;
it drops it only when the original paragraph at the same index already names
the character. Coref kept the paragraph count on every chapter; a chapter whose
count differs adds no resolved paragraph.

| retrieval | before | after |
|---|---|---|
| `select_passages`, status | 13/35 | 18/35 |
| `select_passages`, affiliation and species | 13/35 | 18/35 |
| `select_gap_passages` (relation reconciliation) | 8/35 | 13/35 |

| step (status slot) | before | after |
|---|---|---|
| past the 8000 characters coref reads in a chapter | 8 | 8 |
| dropped as a duplicate of another paragraph | 7 | 0 |
| not linked by coref | 5 | 5 |
| over the token budget (all Alice) | 2 | 4 |

Two of the seven facts the duplicate rule lost now land over Alice's budget
instead: she gives up 29 original passages for 21 rewritten ones (was 18 for
14). The other characters gain 35 passages over the section above, none of
them displacing an original one. They were not judged by hand; a skim finds
the same wrong-cluster pronouns as above (the Dodo's lines going to the Mouse
in chapter III) beside right ones ("How fond the Duchess is of finding
morals in things!").

## The entity trio stops reading the resolved text (STU-2249, 2026-12-11)

Decision: the status, affiliation and species verdicts take their passages
from `chapters.json` only, and check their quotes against it only.
`chapters_resolved.json` is still written; relation reconciliation still reads
it, and the place, person and organization facts keep both variants (not
measured).

Measured on Alice with a model, before STU-2231 (STU-2202 item 13):

| verdicts | with the resolved text | without it |
|---|---|---|
| verdicts returned | 38 | 42 |
| facts found only through the resolved text | 0 | — |
| wrong verdicts traced to a resolved passage | Cheshire Cat `deceased` | — |

The resolved text added no fact and one wrong one. Its wrong passages are the
wrong-cluster pronouns above (the Queen's acts going to the Duchess, the
Dodo's to the Mouse), and the quote gate cannot catch them, since the rewritten
sentence names the character. One book, so this is a removal on the evidence
there is, not a measured recall loss elsewhere.
