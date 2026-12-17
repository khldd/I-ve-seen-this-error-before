"""Compare the base and the fine-tuned embedding model (requirement R7).

Both models are evaluated with the same harness, metrics and configurations on the
``zoo_ft_test`` dataset: the ``zoo_hard`` corpus (24 memory records + Stack Overflow
distractors) with only the queries about the *test* bugs of ``finetune/prepare.py`` and the
held-out bugs (never seen in training). One results file is written to ``eval/results/`` with
both runs, the git commit and the training configuration.

Run from the repository root (after ``finetune/train.py``):
    uv run python finetune/compare.py
"""

import json
from datetime import UTC, datetime
from pathlib import Path

from steb.config import get_settings
from steb.retrieval.benchmark import Config, markdown_table, run_benchmark
from steb.retrieval.dense import SentenceTransformerEmbedder
from steb.zoo.build import read_jsonl, write_jsonl

ROOT = Path(__file__).resolve().parents[1]
HARD = ROOT / "eval" / "datasets" / "zoo_hard"
TEST = ROOT / "eval" / "datasets" / "zoo_ft_test"
MODEL = ROOT / "finetune" / "outputs" / "model"
BASE = "sentence-transformers/all-MiniLM-L6-v2"
CONFIGS = [Config("dense"), Config("hybrid"), Config("dense", "raw")]


def build_test_dataset() -> int:
    """Write the test dataset (queries restricted to test and held-out bugs)."""
    split = json.loads((ROOT / "finetune" / "data" / "test_bugs.json").read_text("utf-8"))
    test_bugs = set(split["test_bugs"])
    held_out_ids = {
        q["query_id"]
        for q in read_jsonl(ROOT / "eval" / "datasets" / "questions.jsonl")
        if q["source"] in split["held_out"]
    }
    queries = [
        q
        for q in read_jsonl(HARD / "queries.jsonl")
        if (q["relevant"] and q["relevant"][0] in test_bugs)
        or str(q["qid"]).rstrip("m") in held_out_ids
    ]
    write_jsonl(TEST / "corpus.jsonl", read_jsonl(HARD / "corpus.jsonl"))
    write_jsonl(TEST / "queries.jsonl", queries)
    return len(queries)


def main() -> None:
    """Run both models and write one comparison file."""
    n = build_test_dataset()
    settings = get_settings()
    runs = {}
    for label, model in (("base", BASE), ("finetuned", str(MODEL))):
        payload = run_benchmark(
            TEST, configs=CONFIGS, settings=settings, embedder=SentenceTransformerEmbedder(model)
        )
        print(f"\n## {label} ({model})\n{markdown_table(payload)}")
        for result in payload["results"]:
            result.pop("runs", None)
        runs[label] = payload
    training = MODEL / "steb_training.json"
    out = {
        "benchmark": "finetune_comparison",
        "dataset": TEST.name,
        "n_queries": n,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git": runs["base"]["git"],
        "training": json.loads(training.read_text("utf-8")) if training.is_file() else None,
        "split": json.loads((ROOT / "finetune" / "data" / "test_bugs.json").read_text("utf-8")),
        "base": runs["base"],
        "finetuned": runs["finetuned"],
    }
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = ROOT / "eval" / "results" / f"finetune_{stamp}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nwritten to {path}")


if __name__ == "__main__":
    main()
