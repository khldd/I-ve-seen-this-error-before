"""Hybrid retrieval: exact fingerprint match + BM25 + dense, fused with RRF, optional reranking.

Pipeline for one query:

1. The query error is processed like a stored record (:func:`analyze_query`).
2. Metadata filters (language, library, project, source, status) select the allowed records.
3. Three retrievers run: **exact** (same fingerprint), **BM25** (FTS5) and **dense** (cosine).
4. Rankings are fused with Reciprocal Rank Fusion. The exact ranking gets a weight of 3, so an
   exact fingerprint match always outranks anything that only matches lexically/semantically.
5. Optionally a cross-encoder reranks the top candidates (exact matches stay pinned on top).
6. Version awareness: when the caller knows its package versions, hits recorded under an
   incompatible major version are annotated and demoted (score x 0.8).

Every hit carries a ``confidence`` in ``[0, 1]`` (1.0 for exact matches, else the reranker
probability or the dense cosine) that the agent uses to decide whether retrieval was strong.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from steb.config import Settings, get_settings
from steb.retrieval.bm25 import bm25_search
from steb.retrieval.dense import DenseIndex, Embedder, HashingEmbedder, SentenceTransformerEmbedder
from steb.retrieval.fusion import reciprocal_rank_fusion
from steb.retrieval.rerank import CrossEncoderReranker, OverlapReranker, Reranker
from steb.retrieval.text import QueryInfo, TextMode, analyze_query, record_text
from steb.retrieval.versions import VersionCheck, compare_versions
from steb.store.models import ErrorRecord
from steb.store.sqlite import Store

__all__ = [
    "Mode",
    "MODES",
    "SearchFilters",
    "Hit",
    "Retriever",
    "build_retriever",
    "make_embedder",
    "make_reranker",
]

Mode = Literal["exact", "bm25", "dense", "hybrid", "hybrid_rerank"]
MODES: tuple[str, ...] = ("exact", "bm25", "dense", "hybrid", "hybrid_rerank")

_EXACT_WEIGHT = 3.0
_MISMATCH_FACTOR = 0.8


@dataclass
class SearchFilters:
    """Metadata filters; each field accepts a value or a list of values (``None`` = any).

    Attributes:
        language: ``python`` / ``javascript`` / ``unknown``.
        library: Main library of the record (e.g. ``pandas``).
        project: Project name.
        source: ``captured``, ``stackoverflow``, ``github`` or ``manual``.
        status: ``resolved`` or ``unresolved``.
    """

    language: str | list[str] | None = None
    library: str | list[str] | None = None
    project: str | list[str] | None = None
    source: str | list[str] | None = None
    status: str | list[str] | None = None

    def as_dict(self) -> dict[str, str | list[str]]:
        """Return only the filters that are set."""
        return {k: v for k, v in vars(self).items() if v not in (None, [], "")}


@dataclass
class Hit:
    """One retrieval result.

    Attributes:
        record: The record.
        score: Final ranking score (fused, possibly reranked / version-adjusted).
        exact: True if the record has the query's fingerprint.
        ranks: Rank of the record in each retriever that returned it (1-based).
        bm25_score: BM25 score, if BM25 returned it.
        dense_score: Cosine similarity, if dense returned it.
        rerank_score: Cross-encoder probability, if reranked.
        version: Version compatibility with the caller's packages.
    """

    record: ErrorRecord
    score: float
    exact: bool = False
    ranks: dict[str, int] = field(default_factory=dict)
    bm25_score: float | None = None
    dense_score: float | None = None
    rerank_score: float | None = None
    version: VersionCheck = field(default_factory=VersionCheck)

    @property
    def confidence(self) -> float:
        """Relevance in ``[0, 1]`` used for the agent's strong/weak (answer/abstain) decision.

        An exact fingerprint match is certain. Otherwise the dense cosine similarity is used:
        on the bug zoo it separates errors that are in the memory from errors that are not
        (``eval/results/retrieval_zoo_hard_*.json``), while the MS MARCO cross-encoder gives
        ~0.99 to almost any traceback pair and is only useful for ranking. The reranker
        probability is a fallback when no dense score exists.
        """
        if self.exact:
            return 1.0
        if self.dense_score is not None:
            return max(0.0, min(1.0, self.dense_score))
        if self.rerank_score is not None:
            return self.rerank_score
        return 0.0


def make_embedder(settings: Settings) -> Embedder:
    """Create the embedder named in the settings (``hashing`` selects the offline fallback).

    Args:
        settings: Settings.

    Returns:
        The embedder.
    """
    if settings.embedding_model.startswith("hashing"):
        return HashingEmbedder()
    return SentenceTransformerEmbedder(settings.embedding_model)


def make_reranker(settings: Settings) -> Reranker:
    """Create the reranker named in the settings (``overlap`` selects the offline stand-in).

    Args:
        settings: Settings.

    Returns:
        The reranker.
    """
    if settings.reranker_model == "overlap":
        return OverlapReranker()
    return CrossEncoderReranker(settings.reranker_model)


class Retriever:
    """Hybrid retriever over a :class:`Store`.

    Args:
        store: The store.
        embedder: Embedding model for dense retrieval.
        reranker: Cross-encoder for ``hybrid_rerank`` (created lazily from settings if omitted).
        text_mode: ``normalized`` or ``raw`` (ablation).
        settings: Settings (RRF k, defaults).
    """

    def __init__(
        self,
        store: Store,
        embedder: Embedder,
        reranker: Reranker | None = None,
        *,
        text_mode: TextMode = "normalized",
        settings: Settings | None = None,
    ) -> None:
        """Create the retriever."""
        self.store = store
        self.settings = settings or get_settings()
        if self.settings.dense_backend == "qdrant":

            from steb.retrieval.qdrant_index import QdrantIndex

            self.dense = QdrantIndex(
                store,
                embedder,
                text_mode,
            )

        elif self.settings.dense_backend == "sqlite":

            self.dense = DenseIndex(
                store,
                embedder,
                text_mode,
            )

        else:

            raise ValueError(
                f"Unknown dense backend: "
                f"{self.settings.dense_backend}"
            )
        self._reranker = reranker
        self.text_mode: TextMode = text_mode

    @property
    def reranker(self) -> Reranker:
        """The reranker (created from settings on first use)."""
        if self._reranker is None:
            self._reranker = make_reranker(self.settings)
        return self._reranker

    def sync(self) -> int:
        """Bring the dense index up to date with the store.

        Returns:
            Number of records (re-)embedded.
        """
        return self.dense.sync()

    def search(
        self,
        error_text: str,
        *,
        k: int | None = None,
        mode: Mode = "hybrid",
        filters: SearchFilters | None = None,
        packages: dict[str, str] | None = None,
        candidates: int = 50,
        rerank_top: int = 20,
        sync: bool = True,
    ) -> list[Hit]:
        """Retrieve the records most relevant to an error.

        Args:
            error_text: The error (traceback, message, pasted text).
            k: Number of hits to return (default from settings).
            mode: ``exact``, ``bm25``, ``dense``, ``hybrid`` or ``hybrid_rerank``.
            filters: Metadata filters.
            packages: The caller's package versions, for version awareness.
            candidates: Candidates fetched from each retriever before fusion.
            rerank_top: Number of fused candidates passed to the reranker.
            sync: Embed new / changed records before searching.

        Returns:
            Hits, best first.

        Raises:
            ValueError: On an unknown mode.
        """
        if mode not in MODES:
            raise ValueError(f"unknown retrieval mode {mode!r}")
        k = k or self.settings.retrieval_top_k
        query = analyze_query(error_text, self.text_mode)
        allowed = self._allowed(filters)
        rankings: dict[str, list[int]] = {}
        bm25_scores: dict[int, float] = {}
        dense_scores: dict[int, float] = {}

        exact_ids = self._exact(query, allowed)
        if mode in ("exact", "hybrid", "hybrid_rerank"):
            rankings["exact"] = exact_ids
        if mode in ("bm25", "hybrid", "hybrid_rerank"):
            res = bm25_search(
                self.store,
                query.bm25_text,
                limit=candidates,
                mode=self.text_mode,
                allowed_ids=allowed,
            )
            rankings["bm25"] = [i for i, _ in res]
            bm25_scores = dict(res)
        if mode in ("dense", "hybrid", "hybrid_rerank"):
            if sync:
                self.dense.sync()
            res = self.dense.search(query.text, limit=candidates, allowed_ids=allowed)
            rankings["dense"] = [i for i, _ in res]
            dense_scores = dict(res)

        fused = reciprocal_rank_fusion(
            rankings, k=self.settings.rrf_k, weights={"exact": _EXACT_WEIGHT}
        )
        if not fused:
            return []
        pool = fused[: max(k, rerank_top if mode == "hybrid_rerank" else k)]
        records = self.store.get_many([i for i, _ in pool], details=True)
        exact_set = set(exact_ids)
        hits = [
            Hit(
                record=records[i],
                score=s,
                exact=i in exact_set,
                ranks={n: r.index(i) + 1 for n, r in rankings.items() if i in r},
                bm25_score=bm25_scores.get(i),
                dense_score=dense_scores.get(i),
            )
            for i, s in pool
            if i in records
        ]
        if mode == "hybrid_rerank":
            self._rerank(query, hits)
        if packages:
            for h in hits:
                h.version = compare_versions(packages, h.record.packages)
                if h.version.status == "mismatch":
                    h.score *= _MISMATCH_FACTOR
        hits.sort(key=lambda h: (not h.exact, -h.score, h.record.id))
        return hits[:k]

    # ------------------------------------------------------------------ helpers

    def _allowed(self, filters: SearchFilters | None) -> set[int] | None:
        if filters is None:
            return None
        active = filters.as_dict()
        if not active:
            return None
        return set(self.store.ids(**active))

    def _exact(self, query: QueryInfo, allowed: set[int] | None) -> list[int]:
        if not query.parsed.exception_type and not query.parsed.message:
            return []
        recs = self.store.find_by_fingerprint(query.fingerprint)
        return [r.id for r in recs if allowed is None or r.id in allowed]

    def _rerank(self, query: QueryInfo, hits: Sequence[Hit]) -> None:
        if not hits:
            return
        scores = self.reranker.score(
            query.text, [record_text(h.record, self.text_mode) for h in hits]
        )
        for h, s in zip(hits, scores, strict=True):
            h.rerank_score = s
            h.score = s + (10.0 if h.exact else 0.0)


def build_retriever(
    store: Store, settings: Settings | None = None, *, text_mode: TextMode = "normalized"
) -> Retriever:
    """Create a retriever from the settings.

    Args:
        store: The store.
        settings: Settings (embedding / reranker models).
        text_mode: Text mode.

    Returns:
        The retriever.
    """
    settings = settings or get_settings()
    return Retriever(store, make_embedder(settings), text_mode=text_mode, settings=settings)
