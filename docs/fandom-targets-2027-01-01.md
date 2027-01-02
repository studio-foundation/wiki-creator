# Fandom Targets per Series (2027-01-01)

What each series' Fandom wiki holds, next to our latest output for that series. Written by `scripts/fandom_targets.py`, no LLM and no network. Companion to [fandom-corpus-stats-2026-08-02.md](fandom-corpus-stats-2026-08-02.md) and [fandom-vs-wiki-creator-capability-gap-2026-08-02.md](fandom-vs-wiki-creator-capability-gap-2026-08-02.md), which average over the corpus.

## Summary

| Series | Wiki | Fandom pages | Our entities | Our exported pages |
| --- | --- | ---: | ---: | ---: |
| Inheritance (Eragon) | `inheritance` | 611 | 465 | 2 |
| Throne of Glass | `throneofglass` | 227 | absent | absent |
| The Stormlight Archive | `stormlightarchive` | 847 | absent | absent |
| The Hollow Star Saga | `hollowstar` | 39 | 236 | absent |

## How to read it

- **Corpus:** scraped up to 2026-08-02. It holds person, place and organization pages with at least 200 characters of body, so not the whole wiki. Object pages were never collected and our taxonomy has no object type, so objects have no target here. A type marked absent on the Fandom side was not scraped for that wiki, which says nothing about the wiki.
- **Us, pages and tiers:** the entities our classification kept, one per name over every tome, whose type the corpus collects or not. It is the most pages a full run could write, not a count of pages written. Factions count as organizations.
- **Us, everything else:** the exported wikitext, read by the same code as the Fandom wikitext. Absent means no page of that type was ever exported.
- **Fandom tier:** a wiki has none, so the length of the prose stands in: principal from 5,000 characters, secondary from 1,000, minor below. The cuts sit between the lengths our own person pages reach by tier on a full run. Our tier comes from mentions in the book, so the two columns agree on a count, not on who is in it.
- **Fill rate:** pages whose field holds a value, over every page of the type, with or without an infobox. "Unknown" counts as empty.
- **Rows:** every token our template declares, plus what the wiki shows on at least 10% of its pages for a field and 5% for a section.

## Inheritance (Eragon)

- **Fandom:** `inheritance`, 611 pages, of which 2 are category listings left out of every rate below.
- **Our entities:** the classified rosters of 6 tome(s) (`01_eragon`, `02_eldest`, `03_brisingr`, `04.5_tales-of-alagaesia`, `04_inheritance`, `05_murtagh`), written 2026-12-12.
- **Our pages:** `output/01_eragon`, 2 page(s) (2 organization), written 2026-12-20. This export is a slice, not a book run: read its rates as examples, not as our level.

### Pages

| Type | Measure | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Pages | 464 | 309 | -155 |
| Person | Pages, principal | 27 | 28 | +1 |
| Person | Pages, secondary | 90 | 89 | -1 |
| Person | Pages, minor | 347 | 192 | -155 |
| Person | Median length (characters) | 472 | absent |  |
| Person | Links to other pages, median | 10 | absent |  |
| Person | Categories, median | 5 | absent |  |
| Place | Pages | 145 | 101 | -44 |
| Place | Pages, principal | 2 | 14 | +12 |
| Place | Pages, secondary | 43 | 30 | -13 |
| Place | Pages, minor | 100 | 57 | -43 |
| Place | Median length (characters) | 573 | absent |  |
| Place | Links to other pages, median | 12 | absent |  |
| Place | Categories, median | 3 | absent |  |
| Organization | Pages | absent | 28 |  |
| Organization | Pages, principal | absent | 2 |  |
| Organization | Pages, secondary | absent | 8 |  |
| Organization | Pages, minor | absent | 18 |  |
| Organization | Median length (characters) | absent | 1,090 |  |
| Organization | Links to other pages, median | absent | 0.5 |  |
| Organization | Categories, median | absent | 2 |  |

### Infobox fill rate

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | Species | 36% | absent |  | yes |
| Person | Gender | 34% | absent |  | yes |
| Person | Affiliation | 33% | absent |  | yes |
| Person | Name | 21% | absent |  | yes |
| Person | Family | 16% | absent |  | yes |
| Person | Death | 12% | absent |  | yes |
| Person | Hair | 11% | absent |  | yes |
| Person | Age | 8% | absent |  | yes |
| Person | Eyes | 8% | absent |  | yes |
| Person | Appears in (tome) | 6% | absent |  | yes |
| Person | Aliases | 6% | absent |  | yes |
| Person | Enemies | 0% | absent |  | yes |
| Person | Friends & Allies | 0% | absent |  | yes |
| Person | Occupation | 0% | absent |  | yes |
| Person | Residence | 0% | absent |  | yes |
| Person | Romance | 0% | absent |  | yes |
| Person | Status | 0% | absent |  | yes |
| Person | Titles | 0% | absent |  | yes |
| Place | Residents | 14% | absent |  | yes |
| Place | Terrain | 14% | absent |  | no |
| Place | Country | 13% | absent |  | yes |
| Place | Name | 13% | absent |  | yes |
| Place | Government | 11% | absent |  | no |
| Place | Industry | 11% | absent |  | no |
| Place | Climate | 10% | absent |  | no |
| Place | Ruler | 10% | absent |  | yes |
| Place | Appears in (tome) | 0% | absent |  | yes |
| Place | Type | 0% | absent |  | yes |

### Sections, share of pages

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | References, notes | 15% | absent |  | yes |
| Person | Biography | 15% | absent |  | yes |
| Person | Appearance | 13% | absent |  | yes |
| Person | Powers | 7% | absent |  | yes |
| Person | Personality | 7% | absent |  | yes |
| Person | Trivia | 6% | absent |  | yes |
| Person | Real-world connections | 5% | absent |  | no |
| Person | Before the events of the book | 5% | absent |  | yes |
| Person | Relationships | 0% | absent |  | yes |
| Person | Narrative role | 0% | absent |  | yes |
| Place | References, notes | 19% | absent |  | yes |
| Place | Biography | 10% | absent |  | yes |
| Place | Real-world connections | 10% | absent |  | no |
| Place | See also | 10% | absent |  | no |
| Place | Appearance | 6% | absent |  | yes |
| Place | Location | 6% | absent |  | no |
| Place | Events | 1% | absent |  | yes |
| Place | Relationships | 0% | absent |  | yes |
| Place | Trivia | 0% | absent |  | yes |

### Page mechanics, share of pages

| Type | Item | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Inline citations (`<ref>`) | 16% | absent |  |
| Person | Quote block | 11% | absent |  |
| Person | Image | 8% | absent |  |
| Person | Heading per tome | 5% | absent |  |
| Place | Image | 71% | absent |  |
| Place | Inline citations (`<ref>`) | 23% | absent |  |
| Place | Quote block | 8% | absent |  |
| Place | Heading per tome | 3% | absent |  |

### Names

| Type | Wiki pages | Also ours | Absent from ours | Our entities | Absent from the corpus |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | 464 | 232 | 232 | 309 | 77 |
| Place | 145 | 71 | 74 | 101 | 28 |
| Organization | 0 | 0 | 0 | 28 | 23 |

275 wiki pages match on a name or an alias, 28 on a name contained in the other. Absent from the corpus is not absent from the wiki: the scrape follows one category per type.

- **Absent from ours, most linked first:** Furnost, The Twins, Boar's Eye, Southern Isles, The Sea, Eragon's elvish guards, Eragön I, Glaerun's Dragon, Catacombs of Dras-Leona, Deity.
- **Absent from the corpus, most mentioned first:** Varden, Dragon Thorn, Glaedr, Urgals, Empire, Thorn, Urû'baen, Lyreth, Carabel, Du Vrangr Gata.
- **Outside the table**, types the corpus does not collect: 8 EVENT, 19 OTHER.

## Throne of Glass

- **Fandom:** `throneofglass`, 227 pages.
- **Our entities:** absent, no tome of this series has a classified roster.
- **Our pages:** absent, no export exists for this series.

### Pages

| Type | Measure | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Pages | 185 | absent |  |
| Person | Pages, principal | 40 | absent |  |
| Person | Pages, secondary | 99 | absent |  |
| Person | Pages, minor | 46 | absent |  |
| Person | Median length (characters) | 1,929 | absent |  |
| Person | Links to other pages, median | 13 | absent |  |
| Person | Categories, median | 8 | absent |  |
| Place | Pages | 42 | absent |  |
| Place | Pages, principal | 2 | absent |  |
| Place | Pages, secondary | 23 | absent |  |
| Place | Pages, minor | 17 | absent |  |
| Place | Median length (characters) | 1,466.5 | absent |  |
| Place | Links to other pages, median | 10.5 | absent |  |
| Place | Categories, median | 4 | absent |  |
| Organization | Pages | absent | absent |  |

### Infobox fill rate

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | Species | 86% | absent |  | yes |
| Person | Status | 84% | absent |  | yes |
| Person | Gender | 82% | absent |  | yes |
| Person | Name | 81% | absent |  | yes |
| Person | Affiliation | 70% | absent |  | yes |
| Person | Titles | 63% | absent |  | yes |
| Person | Hair | 62% | absent |  | yes |
| Person | Eyes | 61% | absent |  | yes |
| Person | Family | 60% | absent |  | yes |
| Person | Aliases | 54% | absent |  | yes |
| Person | Age | 49% | absent |  | yes |
| Person | Appears in (tome) | 43% | absent |  | yes |
| Person | Romance | 39% | absent |  | yes |
| Person | Residence | 36% | absent |  | yes |
| Person | Death | 27% | absent |  | yes |
| Person | Skin | 22% | absent |  | no |
| Person | Ethnicity | 14% | absent |  | no |
| Person | Enemies | 1% | absent |  | yes |
| Person | Occupation | 1% | absent |  | yes |
| Person | Friends & Allies | 0% | absent |  | yes |
| Place | Country | 60% | absent |  | yes |
| Place | Name | 60% | absent |  | yes |
| Place | Type | 60% | absent |  | yes |
| Place | Ruler | 55% | absent |  | yes |
| Place | Notable places | 43% | absent |  | no |
| Place | Appears in (tome) | 40% | absent |  | yes |
| Place | Military | 36% | absent |  | no |
| Place | Age | 19% | absent |  | no |
| Place | Religion | 14% | absent |  | no |
| Place | Population | 12% | absent |  | no |
| Place | Residents | 2% | absent |  | yes |

### Sections, share of pages

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | Biography | 85% | absent |  | yes |
| Person | Appearance | 75% | absent |  | yes |
| Person | Personality | 68% | absent |  | yes |
| Person | References, notes | 61% | absent |  | yes |
| Person | Appearances | 56% | absent |  | no |
| Person | Trivia | 45% | absent |  | yes |
| Person | Powers | 43% | absent |  | yes |
| Person | Relationships | 26% | absent |  | yes |
| Person | Gallery | 16% | absent |  | no |
| Person | Before the events of the book | 11% | absent |  | yes |
| Person | Narrative role | 0% | absent |  | yes |
| Place | Biography | 62% | absent |  | yes |
| Place | References, notes | 55% | absent |  | yes |
| Place | Trivia | 38% | absent |  | yes |
| Place | Residents | 33% | absent |  | no |
| Place | Notable places | 26% | absent |  | no |
| Place | Appearance | 24% | absent |  | yes |
| Place | Geography | 19% | absent |  | no |
| Place | Government | 7% | absent |  | no |
| Place | Events | 2% | absent |  | yes |
| Place | Relationships | 0% | absent |  | yes |

### Page mechanics, share of pages

| Type | Item | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Heading per tome | 59% | absent |  |
| Person | Image | 53% | absent |  |
| Person | Inline citations (`<ref>`) | 46% | absent |  |
| Person | Quote block | 30% | absent |  |
| Place | Image | 79% | absent |  |
| Place | Inline citations (`<ref>`) | 26% | absent |  |
| Place | Heading per tome | 24% | absent |  |
| Place | Quote block | 7% | absent |  |

### Names

Our column is absent: 227 wiki names with nothing to compare.

## The Stormlight Archive

- **Fandom:** `stormlightarchive`, 847 pages, of which 4 are category listings left out of every rate below.
- **Our entities:** absent, no tome of this series has a classified roster.
- **Our pages:** absent, no export exists for this series.

### Pages

| Type | Measure | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Pages | 681 | absent |  |
| Person | Pages, principal | 43 | absent |  |
| Person | Pages, secondary | 172 | absent |  |
| Person | Pages, minor | 466 | absent |  |
| Person | Median length (characters) | 526 | absent |  |
| Person | Links to other pages, median | 9 | absent |  |
| Person | Categories, median | 5 | absent |  |
| Place | Pages | 134 | absent |  |
| Place | Pages, principal | 4 | absent |  |
| Place | Pages, secondary | 42 | absent |  |
| Place | Pages, minor | 88 | absent |  |
| Place | Median length (characters) | 745 | absent |  |
| Place | Links to other pages, median | 9 | absent |  |
| Place | Categories, median | 2 | absent |  |
| Organization | Pages | 28 | absent |  |
| Organization | Pages, principal | 4 | absent |  |
| Organization | Pages, secondary | 9 | absent |  |
| Organization | Pages, minor | 15 | absent |  |
| Organization | Median length (characters) | 828.5 | absent |  |
| Organization | Links to other pages, median | 12.5 | absent |  |
| Organization | Categories, median | 3 | absent |  |

### Infobox fill rate

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | Appears in (tome) | 99% | absent |  | yes |
| Person | Name | 98% | absent |  | yes |
| Person | Gender | 96% | absent |  | yes |
| Person | Nationality | 73% | absent |  | no |
| Person | Occupation | 70% | absent |  | yes |
| Person | Status | 69% | absent |  | yes |
| Person | Ethnicity | 65% | absent |  | no |
| Person | Titles | 30% | absent |  | yes |
| Person | Family | 26% | absent |  | yes |
| Person | Abilities | 24% | absent |  | no |
| Person | Species | 16% | absent |  | yes |
| Person | Aliases | 12% | absent |  | yes |
| Person | Hair | 9% | absent |  | yes |
| Person | Eyes | 8% | absent |  | yes |
| Person | Death | 1% | absent |  | yes |
| Person | Affiliation | 0% | absent |  | yes |
| Person | Age | 0% | absent |  | yes |
| Person | Enemies | 0% | absent |  | yes |
| Person | Friends & Allies | 0% | absent |  | yes |
| Person | Residence | 0% | absent |  | yes |
| Person | Romance | 0% | absent |  | yes |
| Place | Name | 65% | absent |  | yes |
| Place | Type | 64% | absent |  | yes |
| Place | Country | 62% | absent |  | yes |
| Place | Residents | 49% | absent |  | yes |
| Place | Appears in (tome) | 3% | absent |  | yes |
| Place | Ruler | 0% | absent |  | yes |
| Organization | Appears in (tome) | 0% | absent |  | yes |
| Organization | Founder | 0% | absent |  | yes |
| Organization | Headquarters | 0% | absent |  | yes |
| Organization | Members | 0% | absent |  | yes |
| Organization | Name | 0% | absent |  | yes |
| Organization | Status | 0% | absent |  | yes |

### Sections, share of pages

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | References, notes | 99% | absent |  | yes |
| Person | Appearance | 44% | absent |  | yes |
| Person | Personality | 20% | absent |  | yes |
| Person | Characteristics | 19% | absent |  | no |
| Person | Biography | 18% | absent |  | yes |
| Person | Beliefs | 7% | absent |  | no |
| Person | Questions to the author | 6% | absent |  | no |
| Person | Relationships | 6% | absent |  | yes |
| Person | Powers | 5% | absent |  | yes |
| Person | Trivia | 2% | absent |  | yes |
| Person | Before the events of the book | 1% | absent |  | yes |
| Person | Narrative role | 0% | absent |  | yes |
| Place | References, notes | 96% | absent |  | yes |
| Place | Appearance | 25% | absent |  | yes |
| Place | Characteristics | 16% | absent |  | no |
| Place | Biography | 11% | absent |  | yes |
| Place | Residents | 8% | absent |  | no |
| Place | Notable places | 6% | absent |  | no |
| Place | Speculation | 6% | absent |  | no |
| Place | Government | 5% | absent |  | no |
| Place | Questions to the author | 5% | absent |  | no |
| Place | Trivia | 2% | absent |  | yes |
| Place | Events | 1% | absent |  | yes |
| Place | Relationships | 0% | absent |  | yes |
| Organization | References, notes | 100% | absent |  | yes |
| Organization | Members | 29% | absent |  | yes |
| Organization | Biography | 18% | absent |  | yes |
| Organization | Characteristics | 18% | absent |  | no |
| Organization | Questions to the author | 18% | absent |  | no |
| Organization | Speculation | 14% | absent |  | no |
| Organization | Affiliated people | 11% | absent |  | no |
| Organization | Appearance | 11% | absent |  | no |
| Organization | Banner | 7% | absent |  | no |
| Organization | Theory | 7% | absent |  | no |
| Organization | Trivia | 4% | absent |  | yes |
| Organization | Relationships | 0% | absent |  | yes |

### Page mechanics, share of pages

| Type | Item | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Inline citations (`<ref>`) | 100% | absent |  |
| Person | Quote block | 26% | absent |  |
| Person | Image | 15% | absent |  |
| Person | Heading per tome | 3% | absent |  |
| Place | Inline citations (`<ref>`) | 96% | absent |  |
| Place | Image | 42% | absent |  |
| Place | Quote block | 18% | absent |  |
| Organization | Inline citations (`<ref>`) | 100% | absent |  |
| Organization | Image | 39% | absent |  |
| Organization | Quote block | 32% | absent |  |

### Names

Our column is absent: 843 wiki names with nothing to compare.

## The Hollow Star Saga

- **Fandom:** `hollowstar`, 39 pages.
- **Our entities:** the classified rosters of 4 tome(s) (`01_a-dark-and-hollow-star`, `02_a-cruel-and-fated-light`, `03_a-grim-and-sunken-vow`, `04_a-wild-and-ruined-song`), written 2026-12-12.
- **Our pages:** absent, no export exists for this series.

### Pages

| Type | Measure | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Pages | 39 | 185 | +146 |
| Person | Pages, principal | 0 | 26 | +26 |
| Person | Pages, secondary | 11 | 57 | +46 |
| Person | Pages, minor | 28 | 102 | +74 |
| Person | Median length (characters) | 455 | absent |  |
| Person | Links to other pages, median | 8 | absent |  |
| Person | Categories, median | 8 | absent |  |
| Place | Pages | absent | 13 |  |
| Place | Pages, principal | absent | 2 |  |
| Place | Pages, secondary | absent | 3 |  |
| Place | Pages, minor | absent | 8 |  |
| Organization | Pages | absent | 28 |  |
| Organization | Pages, principal | absent | 1 |  |
| Organization | Pages, secondary | absent | 6 |  |
| Organization | Pages, minor | absent | 21 |  |

### Infobox fill rate

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | Species | 100% | absent |  | yes |
| Person | Status | 100% | absent |  | yes |
| Person | Gender | 97% | absent |  | yes |
| Person | Name | 97% | absent |  | yes |
| Person | Affiliation | 64% | absent |  | yes |
| Person | Family | 59% | absent |  | yes |
| Person | Titles | 59% | absent |  | yes |
| Person | Romance | 51% | absent |  | yes |
| Person | Eyes | 46% | absent |  | yes |
| Person | Hair | 46% | absent |  | yes |
| Person | Skin | 46% | absent |  | no |
| Person | Age | 36% | absent |  | yes |
| Person | Abilities | 28% | absent |  | no |
| Person | Aliases | 28% | absent |  | yes |
| Person | Distinct feature | 23% | absent |  | no |
| Person | Sexuality | 13% | absent |  | no |
| Person | Occupation | 5% | absent |  | yes |
| Person | Appears in (tome) | 0% | absent |  | yes |
| Person | Death | 0% | absent |  | yes |
| Person | Enemies | 0% | absent |  | yes |
| Person | Friends & Allies | 0% | absent |  | yes |
| Person | Residence | 0% | absent |  | yes |

### Sections, share of pages

| Type | Item | Fandom | Us | Gap | In our template |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | Biography | 64% | absent |  | yes |
| Person | Personality | 64% | absent |  | yes |
| Person | Appearance | 54% | absent |  | yes |
| Person | Before the events of the book | 46% | absent |  | yes |
| Person | Narrative role | 0% | absent |  | yes |
| Person | Powers | 0% | absent |  | yes |
| Person | References, notes | 0% | absent |  | yes |
| Person | Relationships | 0% | absent |  | yes |
| Person | Trivia | 0% | absent |  | yes |

### Page mechanics, share of pages

| Type | Item | Fandom | Us | Gap |
| --- | --- | ---: | ---: | ---: |
| Person | Heading per tome | 51% | absent |  |
| Person | Image | 13% | absent |  |

### Names

| Type | Wiki pages | Also ours | Absent from ours | Our entities | Absent from the corpus |
| --- | --- | ---: | ---: | ---: | ---: |
| Person | 39 | 35 | 4 | 185 | 136 |
| Place | 0 | 0 | 0 | 13 | 13 |
| Organization | 0 | 0 | 0 | 28 | 26 |

28 wiki pages match on a name or an alias, 7 on a name contained in the other. Absent from the corpus is not absent from the wiki: the scrape follows one category per type.

- **Absent from ours, most linked first:** Serulian Fleur-Viridian, Nayani Larsen, Gar, Gavin Larsen.
- **Absent from the corpus, most mentioned first:** High King Azurean's, Hunter, Court, Seelie Summer, Elyas, Cosmin, Alecto, Courts, Moon, Dark Star.
- **Outside the table**, types the corpus does not collect: 10 OTHER.

## Remaining gaps

What the wikis show and no token of ours renders, ranked like the August audit: coverage first, and only what the book text can answer. Coverage is the mean over the wikis that have the type. An item has to pass the row threshold on two wikis to be ranked.

| # | Gap | Kind | Mean coverage | Wikis | Verdict | Note |
|---:|---|---|---|---:|---|---|
| 1 | Inline citations (`<ref>`) | feature | person 40%, place 48%, organization 100% | 3 of 4 | PARTIAL | only the dated relationship lines carry a `<ref>`, prose and infobox facts do not |
| 2 | Quote block | feature | person 17%, place 11%, organization 32% | 3 of 4 | MISSING | the dialogue is in the text, no slot takes it |
| 3 | Heading per tome | feature | person 30%, place 9% | 2 of 4 | PARTIAL | the series wiki splits a page by tome, a single-tome page does not |
| 4 | Ethnicity | infobox | person 20% | 2 of 4 | MISSING | a people within a species, read where species is |
| 5 | Skin | infobox | person 17% | 2 of 4 | MISSING | the same passages give hair and eyes |
| 6 | Residents | section | place 15% | 2 of 4 | MISSING | the infobox has the slot, no section lists them |
| 7 | Abilities | infobox | person 13% | 2 of 4 | MISSING | the Powers section has the prose, no slot sums it up |
| 8 | Notable places | section | place 11% | 2 of 4 | MISSING | no slot or section for the places a place holds |
| 9 | Government | section | place 5% | 2 of 4 | MISSING |  |

Common on one of these wikis only, at 10% or more in the mean: Nationality (infobox, person 18%); Characteristics (section, person 5%, place 6%, organization 18%); Notable places (infobox, place 14%); Appearances (section, person 14%); Military (infobox, place 12%); Affiliated people (section, organization 11%); Appearance (section, organization 11%).

Out of scope, the book text does not hold them: Image (feature, person 22%, place 64%, organization 39%); Questions to the author (section, person 2%, place 2%, organization 18%); Speculation (section, place 2%, organization 14%); Theory (section, organization 7%); Gallery (section, person 5%); Real-world connections (section, person 1%, place 3%).
