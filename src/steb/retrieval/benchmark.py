"""Retrieval benchmark harness (requirement R4).

A benchmark dataset is a directory with two JSON-lines files:

``corpus.jsonl`` - the documents that make up the memory / knowledge base, one per line::

    {"doc_id": "zoo-001", "text": "<error text>", "source": "captured", "project": "zoo",
     "packages": {"pandas": "2.2.3"}, "fix_note": "...", "fix_commit": "...", "fix_url": "...",
     "title": null, "url": null, "solution": null, "category": "attribute"}

Only ``doc_id`` and ``text`` are required. ``source`` defaults to ``captured``.

``queries.jsonl`` - the evaluation questions, one per line::

    {"qid": "q-001", "query": "<error text>", "relevant": ["zoo-001"], "category": "attribute",
     "packages": {"pandas": "2.2.3"}}

``relevant`` may be empty for unanswerable queries (they are reported separately: the best
hit's confidence is recorded so abstention thresholds can be studied).

The harness ingests the corpus into a fresh in-memory store through the normal pipeline (so
deduplication applies exactly as in real use), runs every requested retrieval configuration and
writes one results file with metrics overall and per category, latency, the git commit and the
full configuration. Retrieved record ids are mapped back to ``doc_id`` values; when several
corpus documents were merged into one record by deduplication, that record counts as each of
them.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, median
from typing import Any

from steb.config import Settings, get_settings
from steb.ingest.pipeline import process
from steb.retrieval.dense import Embedder
from steb.retrieval.hybrid import Mode, Retriever, make_embedder
from steb.retrieval.metrics import summarize
from steb.retrieval.rerank import Reranker
from steb.retrieval.text import TextMode
from steb.store.models import CaptureContext, Source
from steb.store.sqlite import Store

__all__ = [
    "Dataset",
    "Config",
    "load_dataset",
    "build_store",
    "run_config",
    "run_benchmark",
    "git_state",
]


@dataclass
class Dataset:
    """A loaded benchmark dataset.

    Attributes:
        name: Directory name.
        corpus: Corpus documents.
        queries: Evaluation queries.
    """

    name: str
    corpus: list[dict[str, Any]]
    queries: list[dict[str, Any]]


@dataclass(frozen=True)
class Config:
    """One retrieval configuration to evaluate.

    Attributes:
        mode: Retrieval mode.
        text_mode: ``normalized`` or ``raw``.
        label: Name used in the results (defaults to ``mode/text_mode``).
    """

    mode: Mode
    text_mode: TextMode = "normalized"
    label: str = ""

    @property
    def name(self) -> str:
        """The configuration's label."""
        return self.label or f"{self.mode}/{self.text_mode}"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{n}: invalid JSON ({exc})") from exc
    return rows


def load_dataset(directory: str | Path) -> Dataset:
    """Load and validate a dataset directory.

    Args:
        directory: Directory containing ``corpus.jsonl`` and ``queries.jsonl``.

    Returns:
        The dataset.

    Raises:
        ValueError: On missing fields, duplicate ids or unknown relevant ids.
    """
    d = Path(directory)
    corpus = _read_jsonl(d / "corpus.jsonl")
    queries = _read_jsonl(d / "queries.jsonl")
    ids = [doc.get("doc_id") for doc in corpus]
    if any(not i for i in ids) or any(not doc.get("text") for doc in corpus):
        raise ValueError("every corpus document needs doc_id and text")
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate doc_id in corpus")
    known = set(ids)
    qids = set()
    for q in queries:
        if not q.get("qid") or "query" not in q:
            raise ValueError("every query needs qid and query")
        if q["qid"] in qids:
            raise ValueError(f"duplicate qid {q['qid']}")
        qids.add(q["qid"])
        unknown = set(q.get("relevant", [])) - known
        if unknown:
            raise ValueError(f"query {q['qid']} references unknown docs {sorted(unknown)}")
    return Dataset(d.name, corpus, queries)


def build_store(dataset: Dataset) -> tuple[Store, dict[int, set[str]]]:
    """Ingest a corpus into a fresh in-memory store.

    Args:
        dataset: The dataset.

    Returns:
        The store and the mapping ``record_id -> {doc_id, ...}``.
    """
    store = Store(":memory:")
    mapping: dict[int, set[str]] = defaultdict(set)
    for doc in dataset.corpus:
        source = Source(doc.get("source", "captured"))
        ctx = None
        if source == Source.CAPTURED:
            ctx = CaptureContext(
                command=doc.get("command", ""),
                project=doc.get("project", dataset.name),
                packages=dict(doc.get("packages", {})),
                language=doc.get("language", "unknown"),
                exit_code=1,
            )
        draft, _ = process(
            doc["text"],
            ctx,
            source=source,
            project=None if ctx else doc.get("project", ""),
            title=doc.get("title"),
            url=doc.get("url"),
            solution=doc.get("solution"),
            external_id=doc.get("external_id") or (doc["doc_id"] if ctx is None else None),
            tags=doc.get("tags", []),
            extra_literals=(),
        )
        if ctx is None:
            draft.packages = dict(doc.get("packages", {}))
        rid = store.upsert_error(draft).record_id
        mapping[rid].add(doc["doc_id"])
        if any(doc.get(k) for k in ("fix_note", "fix_commit", "fix_url")):
            store.link_fix(
                rid,
                commit_sha=doc.get("fix_commit"),
                note=doc.get("fix_note"),
                url=doc.get("fix_url"),
            )
    return store, dict(mapping)


def _expand(record_ids: Iterable[int], mapping: dict[int, set[str]]) -> list[str]:
    out: list[str] = []
    for rid in record_ids:
        for doc_id in sorted(mapping.get(rid, ())):
            if doc_id not in out:
                out.append(doc_id)
    return out


def run_config(
    store: Store,
    mapping: dict[int, set[str]],
    dataset: Dataset,
    config: Config,
    *,
    embedder: Embedder,
    reranker: Reranker | None,
    settings: Settings,
    k_max: int = 10,
    ks: Sequence[int] = (1, 3, 5, 10),
) -> dict[str, Any]:
    """Evaluate one configuration on a dataset.

    Args:
        store: Store built by :func:`build_store`.
        mapping: Record id -> doc ids.
        dataset: The dataset.
        config: The configuration.
        embedder: Embedding model.
        reranker: Reranker (required for ``hybrid_rerank``).
        settings: Settings (RRF k).
        k_max: Number of hits retrieved per query.
        ks: Recall cut-offs.

    Returns:
        Metrics overall / per category, unanswerable statistics, latency and per-query runs.
    """
    retriever = Retriever(store, embedder, reranker, text_mode=config.text_mode, settings=settings)
    t0 = time.perf_counter()
    retriever.sync()
    index_seconds = time.perf_counter() - t0
    runs: list[dict[str, Any]] = []
    latencies: list[float] = []
    for q in dataset.queries:
        start = time.perf_counter()
        hits = retriever.search(
            q["query"],
            k=k_max,
            mode=config.mode,
            packages=q.get("packages") or None,
            sync=False,
        )
        latencies.append((time.perf_counter() - start) * 1000)
        runs.append(
            {
                "qid": q["qid"],
                "category": q.get("category", "uncategorized"),
                "relevant": list(q.get("relevant", [])),
                "retrieved": _expand((h.record.id for h in hits), mapping),
                "top_confidence": round(hits[0].confidence, 4) if hits else 0.0,
                "top_exact": bool(hits and hits[0].exact),
            }
        )
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        by_cat[r["category"]].append(r)
    unanswerable = [r for r in runs if not r["relevant"]]
    answerable = [r for r in runs if r["relevant"]]
    return {
        "config": config.name,
        "mode": config.mode,
        "text_mode": config.text_mode,
        "overall": summarize(runs, ks),
        "per_category": {c: summarize(rs, ks) for c, rs in sorted(by_cat.items())},
        "unanswerable": {
            "n": len(unanswerable),
            "mean_top_confidence": round(fmean(r["top_confidence"] for r in unanswerable), 4)
            if unanswerable
            else None,
            "mean_top_confidence_answerable": round(
                fmean(r["top_confidence"] for r in answerable), 4
            )
            if answerable
            else None,
        },
        "latency_ms": {
            "median": round(median(latencies), 2) if latencies else None,
            "mean": round(fmean(latencies), 2) if latencies else None,
            "index_seconds": round(index_seconds, 2),
        },
        "runs": runs,
    }


def git_state(cwd: str | Path = ".") -> dict[str, Any]:
    """Return the current git commit and whether the working tree is dirty.

    Args:
        cwd: Directory inside the repository.

    Returns:
        ``{"commit": sha | None, "dirty": bool | None}``.
    """

    def git(*args: str) -> str | None:
        try:
            out = subprocess.run(
                ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=10, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() if out.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain")
    return {"commit": commit, "dirty": bool(status) if status is not None else None}


DEFAULT_CONFIGS: tuple[Config, ...] = (
    Config("exact"),
    Config("bm25"),
    Config("dense"),
    Config("hybrid"),
    Config("hybrid_rerank"),
    Config("bm25", "raw"),
    Config("dense", "raw"),
    Config("hybrid", "raw"),
)


def run_benchmark(
    dataset_dir: str | Path,
    *,
    configs: Sequence[Config] = DEFAULT_CONFIGS,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    output_dir: str | Path | None = None,
    keep_runs: bool = True,
) -> dict[str, Any]:
    """Run all configurations on a dataset and optionally write a results file.

    Args:
        dataset_dir: Dataset directory.
        configs: Configurations to evaluate.
        settings: Settings (models, RRF k).
        embedder: Embedder override (e.g. a fine-tuned model or the hashing embedder).
        reranker: Reranker override.
        output_dir: Where to write ``retrieval_<dataset>_<timestamp>.json``; ``None`` skips it.
        keep_runs: Keep per-query runs in the results (useful for error analysis).

    Returns:
        The results dictionary (also written to disk when ``output_dir`` is given).
    """
    settings = settings or get_settings()
    dataset = load_dataset(dataset_dir)
    store, mapping = build_store(dataset)
    embedder = embedder or make_embedder(settings)
    if reranker is None and any(c.mode == "hybrid_rerank" for c in configs):
        from steb.retrieval.hybrid import make_reranker

        reranker = make_reranker(settings)
    results = []
    for cfg in configs:
        res = run_config(
            store, mapping, dataset, cfg, embedder=embedder, reranker=reranker, settings=settings
        )
        if not keep_runs:
            res.pop("runs")
        results.append(res)
    payload: dict[str, Any] = {
        "benchmark": "retrieval",
        "dataset": dataset.name,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git": git_state(),
        "config": {
            "embedding_model": embedder.name,
            "reranker_model": reranker.name if reranker else None,
            "rrf_k": settings.rrf_k,
            "n_corpus_docs": len(dataset.corpus),
            "n_records_after_dedup": store.count(),
            "n_queries": len(dataset.queries),
        },
        "results": results,
    }
    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = out / f"retrieval_{dataset.name}_{stamp}.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        payload["path"] = str(path)
    store.close()
    return payload


def markdown_table(payload: dict[str, Any], ks: Sequence[int] = (1, 3, 5, 10)) -> str:
    """Render the overall metrics of a results payload as a Markdown table.

    Args:
        payload: Output of :func:`run_benchmark`.
        ks: Recall cut-offs to show.

    Returns:
        The table.
    """
    head = "| config | n | " + " | ".join(f"R@{k}" for k in ks) + " | MRR | median ms |"
    sep = "|---" * (len(ks) + 4) + "|"
    lines = [head, sep]
    for r in payload["results"]:
        o = r["overall"]
        cells = [f"{o.get(f'recall@{k}', 0):.3f}" for k in ks]
        lines.append(
            f"| {r['config']} | {o.get('n', 0)} | "
            + " | ".join(cells)
            + f" | {o.get('mrr', 0):.3f} | {r['latency_ms']['median']} |"
        )
    return "\n".join(lines)


__all__ += ["DEFAULT_CONFIGS", "markdown_table"]
