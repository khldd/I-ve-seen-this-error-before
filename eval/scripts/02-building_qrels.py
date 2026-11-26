"""Step 2: build the memory and the relevance judgments (qrels).

Like labs/05-Evaluation/02-buidling_qrels.py: for each question we find which stored record
is relevant. Here the "chunks" are the errors of the personal memory (SQLite), and the record
id is the error id. We first build the memory the way a developer would: run each bug with
`steb run`, then attach its fix with `steb fix`.

Run from the repository root:   uv run python eval/scripts/02-building_qrels.py
"""

from pathlib import Path

from steb.store.database import ErrorStore
from steb.zoo.build import build_memory, build_qrels, read_jsonl, write_json
from steb.zoo.catalog import load_catalog

REPO = Path(__file__).resolve().parents[2]
DATASETS = REPO / "eval" / "datasets"
DB_PATH = REPO / "data" / "zoo.db"          # gitignored (*.db)
benchmark_file = DATASETS / "questions.jsonl"


# 1. Build the memory from scratch (a fresh database every time)

DB_PATH.parent.mkdir(parents=True, exist_ok=True)
for leftover in DB_PATH.parent.glob(DB_PATH.name + "*"):
    leftover.unlink()

cases = load_catalog()
with ErrorStore(DB_PATH) as store:
    error_ids = build_memory(store, cases)
print(f"Memory built: {len(error_ids)} errors with their fix, in {DB_PATH}")


# 2. For every question, the relevant record is the error of the same bug

bench = read_jsonl(benchmark_file)
qrels = build_qrels(bench, error_ids)

for q in bench:
    if q["kind"] == "answerable" and not qrels[q["query_id"]]:
        print("No relevant record found for", q["query_id"])


# 3. Save

write_json(DATASETS / "qrels.json", qrels)
write_json(DATASETS / "memory.json", error_ids)
print("Saved qrels.json and memory.json")
