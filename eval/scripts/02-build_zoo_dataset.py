"""Step 2: turn the bug zoo and the frozen questions into a retrieval benchmark dataset.

The memory side (``corpus.jsonl``) is the *original* error of every in-memory bug, as the
developer hit it the first time, with the fix note they wrote down. The query side
(``queries.jsonl``) is the 150 frozen questions of step 1, each with the bug id that answers it
(an empty list for the 30 questions about held-out bugs, where steb should abstain).

Run from the repository root:   uv run python eval/scripts/02-build_zoo_dataset.py
Then benchmark it:
    uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/zoo
"""

from pathlib import Path

from steb.zoo.build import build_benchmark_dataset, read_jsonl, write_jsonl
from steb.zoo.catalog import load_catalog

DATASETS = Path(__file__).resolve().parents[1] / "datasets"
OUTPUT = DATASETS / "zoo"

cases = load_catalog()
questions = read_jsonl(DATASETS / "questions.jsonl")
corpus, queries = build_benchmark_dataset(cases, questions)
write_jsonl(OUTPUT / "corpus.jsonl", corpus)
write_jsonl(OUTPUT / "queries.jsonl", queries)
answerable = sum(bool(q["relevant"]) for q in queries)
print(f"{len(corpus)} memory records, {len(queries)} queries ({answerable} answerable) in {OUTPUT}")
