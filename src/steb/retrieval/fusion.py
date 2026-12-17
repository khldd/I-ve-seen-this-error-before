"""Reciprocal Rank Fusion (Cormack, Clarke & Buettcher, SIGIR 2009).

Each retriever contributes ``weight / (k + rank)`` for every document it returns (ranks start at
1). RRF only needs ranks, not scores, so BM25 scores and cosine similarities never have to be
calibrated against each other.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

__all__ = ["reciprocal_rank_fusion"]


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[int]],
    *,
    k: int = 60,
    weights: Mapping[str, float] | None = None,
) -> list[tuple[int, float]]:
    """Fuse several rankings of document ids.

    Args:
        rankings: Retriever name -> document ids, best first. Duplicate ids within one ranking
            only count at their best position.
        k: The RRF constant; larger values flatten the contribution of top ranks.
        weights: Optional per-retriever weights (default 1.0).

    Returns:
        ``(doc_id, fused_score)`` pairs sorted by score descending; ties are broken by the best
        rank any retriever gave the document, then by id.

    Raises:
        ValueError: If ``k`` is negative.
    """
    if k < 0:
        raise ValueError("k must be >= 0")
    weights = weights or {}
    scores: dict[int, float] = {}
    best_rank: dict[int, int] = {}
    for name, ids in rankings.items():
        w = weights.get(name, 1.0)
        seen: set[int] = set()
        for rank, doc_id in enumerate(ids, start=1):
            if doc_id in seen:
                continue
            seen.add(doc_id)
            scores[doc_id] = scores.get(doc_id, 0.0) + w / (k + rank)
            best_rank[doc_id] = min(best_rank.get(doc_id, rank), rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], best_rank[kv[0]], kv[0]))
