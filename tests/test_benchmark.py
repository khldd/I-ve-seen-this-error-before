import json
from pathlib import Path

import pytest

from steb.retrieval.benchmark import Config, load_dataset, markdown_table, run_benchmark
from steb.retrieval.dense import HashingEmbedder
from steb.retrieval.rerank import OverlapReranker

SMOKE = Path(__file__).resolve().parents[1] / "eval" / "datasets" / "smoke"


def test_smoke_dataset_loads() -> None:
    ds = load_dataset(SMOKE)
    assert len(ds.corpus) == 12 and len(ds.queries) == 16


def test_run_benchmark_writes_results(tmp_path: Path, steb_home: Path) -> None:
    payload = run_benchmark(
        SMOKE,
        configs=[Config("bm25"), Config("hybrid"), Config("hybrid_rerank", "raw")],
        embedder=HashingEmbedder(),
        reranker=OverlapReranker(),
        output_dir=tmp_path,
    )
    written = json.loads(Path(payload["path"]).read_text(encoding="utf-8"))
    assert written["dataset"] == "smoke"
    assert "commit" in written["git"]
    assert [r["config"] for r in written["results"]] == [
        "bm25/normalized",
        "hybrid/normalized",
        "hybrid_rerank/raw",
    ]
    hybrid = written["results"][1]
    assert hybrid["overall"]["n"] == 14  # two unanswerable queries excluded
    assert hybrid["unanswerable"]["n"] == 2
    assert 0.0 <= hybrid["overall"]["mrr"] <= 1.0
    assert "| hybrid/normalized |" in markdown_table(written)


def test_dataset_validation(tmp_path: Path) -> None:
    (tmp_path / "corpus.jsonl").write_text('{"doc_id": "a", "text": "KeyError: 1"}\n')
    (tmp_path / "queries.jsonl").write_text('{"qid": "q", "query": "x", "relevant": ["b"]}\n')
    with pytest.raises(ValueError, match="unknown docs"):
        load_dataset(tmp_path)
