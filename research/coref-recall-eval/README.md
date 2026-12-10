# coref-recall-eval (STU-770)

| decides | for |
|---|---|
| how many pronoun-only facts the coref-resolved text (STU-763) puts in front of the verdict agents | keeping, fixing or dropping `chapters_resolved.json` |

The book is *Alice's Adventures in Wonderland*, `coref: true` and with its EPUB
in the repo. `gold.json` holds 35 facts whose paragraph never names the
character: 32 stated through a pronoun, 3 through another noun ("the Lizard" for
Bill). They were written before the resolved text was read.

`measure.py` calls production retrieval (`search_chapters`, `select_passages`,
`select_gap_passages`) with and without `chapters_resolved.json`, and names the
step that lost each missed fact. It calls no model: it measures the evidence a
verdict receives, not the verdict. Results: [`results.md`](results.md).

## Run

From the repo root, with `pip install -e ".[models,coref]"` then
`pip install -r research/coref-recall-eval/requirements.txt`:

    cd research/coref-recall-eval
    python build_corpus.py               # about 6 minutes on 8 CPU cores
    python build_corpus.py --uncapped    # coref over whole chapters
    python measure.py [corpus | corpus-uncapped] [--added]

`--added` prints every passage the resolved text adds.

    cd research/coref-recall-eval && PYTHONPATH=../.. python -m pytest tests/ -q
