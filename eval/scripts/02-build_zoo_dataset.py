"""Step 2: turn the bug zoo and the frozen questions into retrieval benchmark datasets.

``eval/datasets/zoo`` (tracked): the memory side (``corpus.jsonl``) is the *original* error of
every in-memory bug, as the developer hit it the first time, with the fix note they wrote down.
The query side (``queries.jsonl``) is the 150 frozen questions of step 1, each with the bug id
that answers it (an empty list for the 30 questions about held-out bugs, where steb should
abstain). With only 24 records this set is easy.

``eval/datasets/zoo_hard``: the same memory plus the Stack Overflow knowledge base as
distractors (about 400 documents, from ``eval/scripts/fetch_stackoverflow.py``), and every
question twice: in full and message-only (last line of the error). The query file and the list
of Stack Overflow ids are tracked; the corpus is rebuilt locally because raw Stack Overflow data
is not committed.

The memory side of ``zoo`` is frozen: it is only regenerated with ``--rebuild`` (re-running the
bugs gives new temporary folder names, so the raw text would change on every machine).

Run from the repository root:   uv run python eval/scripts/02-build_zoo_dataset.py
Then benchmark it:
    uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/zoo_hard
"""

import argparse
from pathlib import Path

from steb.zoo.build import (
    build_benchmark_dataset,
    harder_queries,
    kb_distractors,
    read_jsonl,
    write_jsonl,
)
from steb.zoo.catalog import load_catalog

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "eval" / "datasets"
KB_FILE = ROOT / "data" / "raw" / "stackoverflow.jsonl"

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--rebuild", action="store_true", help="re-run the bugs for a new corpus")
args = parser.parse_args()

cases = load_catalog()
questions = read_jsonl(DATASETS / "questions.jsonl")
frozen = DATASETS / "zoo" / "corpus.jsonl"
originals = None
if frozen.is_file() and not args.rebuild:
    originals = {str(d["doc_id"]): str(d["text"]) for d in read_jsonl(frozen)}
corpus, queries = build_benchmark_dataset(cases, questions, originals)
write_jsonl(frozen, corpus)
write_jsonl(DATASETS / "zoo" / "queries.jsonl", queries)
answerable = sum(bool(q["relevant"]) for q in queries)
print(f"zoo: {len(corpus)} memory records, {len(queries)} queries ({answerable} answerable)")

hard = DATASETS / "zoo_hard"
hard_queries = harder_queries(queries)
write_jsonl(hard / "queries.jsonl", hard_queries)
if KB_FILE.is_file():
    distractors = kb_distractors(KB_FILE)
    write_jsonl(hard / "corpus.jsonl", corpus + distractors)
    ids = "\n".join(str(d["external_id"]).split(":", 1)[1] for d in distractors)
    (hard / "stackoverflow_ids.txt").write_text(ids + "\n", encoding="utf-8", newline="\n")
    print(f"zoo_hard: {len(corpus)} + {len(distractors)} documents, {len(hard_queries)} queries")
else:
    print(f"zoo_hard: {KB_FILE} not found, run eval/scripts/fetch_stackoverflow.py first")
