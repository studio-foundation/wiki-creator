# Quickstart: from an EPUB to a wiki

This takes you from a fresh clone to a wiki open in your browser, using a
four-chapter novella that ships with the repository. You need no API key and no
book of your own. Installing takes a few minutes. The run itself depends on your
machine: on a processor alone, with no graphics card, it took over two hours.

## 1. Install

You need Linux or macOS, `git`, **Python 3.11 or newer**, and **Node.js 20 or
22** (only for the browser preview in step 4).

```bash
# The Studio CLI, which runs the pipeline
curl -fsSL https://raw.githubusercontent.com/studio-foundation/studio/main/install.sh | sh

git clone https://github.com/studio-foundation/wiki-creator.git
cd wiki-creator
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .studio/config.example.yaml .studio/config.yaml
```

Run `source .venv/bin/activate` again in every new terminal: the pipeline uses
whichever Python is active. The `dev` extra includes the small English language
model, which is all the novella needs.

Check the install:

```bash
studio --version   # 0.31.0 or newer
wiki ls            # lists the books; one is marked (novella)
```

## 2. Choose a language model

The pipeline asks a language model to read and write. Pick one.

**A. Ollama: free, on your own machine, no account.** Install
[Ollama](https://ollama.com/download), then download a model. This one is a 7 GB
download and needs about 10 GB of free memory. It runs without a graphics card,
but slowly: the novella took 2 h 13 min on a 6-core processor.

```bash
ollama pull gemma4
```

Ollama's default context window can be too short for the pipeline's prompts.
Quit Ollama if it is running, then start it with a longer one and leave this
terminal open:

```bash
OLLAMA_CONTEXT_LENGTH=32768 ollama serve
```

In the terminal where you installed Wiki Creator, point every stage at it:

```bash
export STUDIO_BULK_PROVIDER=ollama  STUDIO_BULK_MODEL=gemma4
export STUDIO_SMART_PROVIDER=ollama STUDIO_SMART_MODEL=gemma4
export STUDIO_BULK_CONCURRENCY=1    STUDIO_SMART_CONCURRENCY=1
```

The last line sends one request at a time. Without it, requests queue behind
each other and time out.

**B. Claude Code: faster and better pages, needs a Claude account.** If the
[`claude` command](https://code.claude.com/docs/en/setup) is installed and logged
in, there is nothing to set: it is the default. The run counts against your
Claude usage.

The prompts were tuned and measured on option B (Claude Haiku 4.5). Expect
rougher pages from a small local model.

## 3. Build the wiki

```bash
wiki book run novella
```

You will see four pipelines go by: extraction, resolution, preparation and
export. The run makes about 30 model calls, plus retries, and everything else
takes seconds. The pages are the long part: on a slow machine, some calls run past
five minutes, get cut off and are sent again.

A failed or interrupted run costs little: run the same command again, and the
fan-out calls that already succeeded are reused.

## 4. Read it

```bash
wiki preview novella
```

The first call builds the preview app, then your browser opens on the wiki. The
wikitext files, ready to paste into Fandom or any MediaWiki, are here:

```text
public_domain/wiki_creator/salt_guild_ledger/output/01-salt_guild_ledger/
├── Main_Page.wiki      # the home page
├── Synopsis.wiki       # the plot
├── categories.wiki
├── characters/         # one page per character: Mira Vale, Captain Elias Thorn
├── locations/          # Port Saffron
├── events/             # one page per major event
└── templates/          # the infobox templates to install on your wiki
```

To see what a full novel gives before running one, open a wiki that is already
built: `wiki preview alice_in_wonderland`.

## 5. Use your own book

```bash
pip install -e ".[models]"          # the large English and French models, ~1 GB
wiki book add path/to/my-book.epub  # copies the book in, writes a starter config
wiki ls                             # shows its name
wiki book run my-book --max-chapters 3
```

`--max-chapters 3` is a cheap first look. Drop it for the whole book, which takes
hundreds of model calls.

Two things to check in the starter config, next to your EPUB under `library/`:

- **The book is not in English.** The starter always says
  `spacy_model: en_core_web_lg`. For French, write `fr_core_news_lg`.
- **Its names are invented** (*Eragon* rather than *Narnia*'s Peter and Lucy).
  Add `ner: {invented_names: true}` and run `pip install -e ".[gliner]"`.

[Describing your book](book-yaml.md) covers the rest. Bring your own EPUBs: the
copyrighted books listed by `wiki ls` ship as configs only, and their wikis
cannot run until you supply the file.

## When something goes wrong

| You see | Do this |
| -- | -- |
| `wiki: command not found` | `source .venv/bin/activate` |
| `ModuleNotFoundError` during a run | Same: the run picked up another Python. |
| `studio: command not found` | Open a new terminal, or follow what the installer printed about your `PATH`. |
| `Provider not found: ${STUDIO_...}`, or `concurrency` rejected | Your Studio is too old: `studio upgrade`. |
| Ollama requests time out | Check that the `CONCURRENCY` variables are set in this terminal, or use a smaller model. |
| The preview says npm is missing | Install Node.js 20 or 22. |
| `no book matches ...` | `wiki ls` prints the names that work. |

## Next

- [Tutorial](tutorial.md): the same novella, one pipeline at a time, opening each
  file it writes.
- [Describing your book](book-yaml.md): the settings.
