"""Run the retrieval benchmark and write a results file to ``eval/results/``.

Usage (from the repo root)::

    uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/<name>
    uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/smoke --hashing --no-save

Options select the configurations (``--configs bm25/normalized,hybrid/raw``), the embedding model
(``--embedding-model`` path or id, e.g. a fine-tuned model in ``finetune/outputs/``) and whether
per-query runs are kept. The Markdown summary table is printed at the end.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from steb.config import get_settings
from steb.retrieval.benchmark import DEFAULT_CONFIGS, Config, markdown_table, run_benchmark
from steb.retrieval.dense import HashingEmbedder, SentenceTransformerEmbedder
from steb.retrieval.hybrid import MODES
from steb.retrieval.rerank import OverlapReranker

ROOT = Path(__file__).resolve().parents[2]


def parse_configs(spec: str | None) -> list[Config]:
    """Parse ``mode/text_mode`` items separated by commas."""
    if not spec:
        return list(DEFAULT_CONFIGS)
    out = []
    for item in spec.split(","):
        mode, _, text_mode = item.strip().partition("/")
        if mode not in MODES or (text_mode or "normalized") not in ("normalized", "raw"):
            raise SystemExit(f"bad config {item!r}")
        out.append(Config(mode, text_mode or "normalized"))  # type: ignore[arg-type]
    return out


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--dataset", required=True, help="dataset directory")
    ap.add_argument("--configs", help="comma-separated mode/text_mode list (default: all)")
    ap.add_argument("--embedding-model", help="override EMBEDDING_MODEL (id or local path)")
    ap.add_argument(
        "--hashing",
        action="store_true",
        help="offline hashing embedder + overlap reranker (no downloads)",
    )
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"), help="results directory")
    ap.add_argument("--no-save", action="store_true", help="don't write a results file")
    ap.add_argument("--no-runs", action="store_true", help="drop per-query runs from the file")
    args = ap.parse_args(argv)

    settings = get_settings()
    embedder = None
    reranker = None
    if args.hashing:
        embedder, reranker = HashingEmbedder(), OverlapReranker()
    elif args.embedding_model:
        embedder = SentenceTransformerEmbedder(args.embedding_model)
    payload = run_benchmark(
        args.dataset,
        configs=parse_configs(args.configs),
        settings=settings,
        embedder=embedder,
        reranker=reranker,
        output_dir=None if args.no_save else args.out,
        keep_runs=not args.no_runs,
    )
    print(f"dataset {payload['dataset']}: {payload['config']}")
    print(markdown_table(payload))
    if "path" in payload:
        print(f"\nwritten to {payload['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
