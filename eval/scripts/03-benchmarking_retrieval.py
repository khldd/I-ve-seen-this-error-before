"""Step 3: benchmark the retrieval strategies.

Like labs/05-Evaluation/03-benchmarking_retrieval.ipynb: for each strategy, retrieve for every
question and compute precision / recall at K (plus MRR). In Phase 2 the strategies are the
three exact-match baselines; BM25, dense, hybrid and reranking are added in Phase 4 and will
be compared with these numbers.

Run from the repository root:   uv run python eval/scripts/03-benchmarking_retrieval.py
"""

import json
import subprocess
from datetime import date
from pathlib import Path

from steb.store.database import ErrorStore
from steb.zoo.baselines import make_baselines
from steb.zoo.build import read_jsonl, write_json
from steb.zoo.metrics import evaluate

REPO = Path(__file__).resolve().parents[2]
DATASETS = REPO / "eval" / "datasets"
DB_PATH = REPO / "data" / "zoo.db"
RESULTS_FILE = REPO / "eval" / "results" / "baseline_exact_match.json"


# 1. Load the questions, the qrels and the memory

benchmark_questions = read_jsonl(DATASETS / "questions.jsonl")
with open(DATASETS / "qrels.json", encoding="utf-8") as file:
    qrels = json.load(file)

store = ErrorStore(DB_PATH)
retrieval_strategies = make_baselines(store)


# 2. Run every strategy on every question

results = {}
for name, retriever in retrieval_strategies.items():
    print(f"{5 * '='} Retrieval strategy: {name} {5 * '='}")
    results[name] = evaluate(retriever, benchmark_questions, qrels)
    overall = results[name]["overall"]
    print(
        f" recall@1 : {overall['recall@1']}, mrr : {overall['mrr']}, "
        f"false accept rate : {results[name]['false_accept_rate']}"
    )
store.close()


# 3. Show the table, one row per strategy and one column per variant (recall@1)

variants = list(results["fingerprint"]["by_variant"])
print("\nrecall@1 by variant")
print(f"{'strategy':<17}" + "".join(f"{v:>9}" for v in variants) + f"{'overall':>9}")
for name, result in results.items():
    row = "".join(f"{result['by_variant'][v]['recall@1']:>9.2f}" for v in variants)
    print(f"{name:<17}{row}{result['overall']['recall@1']:>9.2f}")


# 4. Save (every number in the report must come from a results file like this one)

try:
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.strip()
except (OSError, subprocess.CalledProcessError):
    commit = None

write_json(
    RESULTS_FILE,
    {
        "date": date.today().isoformat(),
        "git_commit": commit,
        "dataset": "eval/datasets/questions.jsonl",
        "strategies": results,
    },
)
print("\nSaved", RESULTS_FILE)
