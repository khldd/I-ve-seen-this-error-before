"""Retrieval metrics: Recall@k and Mean Reciprocal Rank.

For each query the ranked list of retrieved ids is compared with the set of relevant ids.
``recall@k`` is the fraction of relevant ids found in the top ``k`` (for the common case of a
single relevant record this is the hit rate). ``reciprocal_rank`` is ``1 / rank`` of the first
relevant id (0 if none is retrieved). Queries without relevant ids (unanswerable queries) are
excluded from these metrics and evaluated separately (abstention).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from statistics import fmean

__all__ = ["recall_at_k", "reciprocal_rank", "summarize"]


def recall_at_k(retrieved: Sequence[str], relevant: Iterable[str], k: int) -> float:
    """Fraction of relevant ids that appear in the top ``k`` retrieved ids.

    Args:
        retrieved: Retrieved ids, best first.
        relevant: Relevant ids.
        k: Cut-off.

    Returns:
        Recall in ``[0, 1]``; 0.0 when there are no relevant ids.
    """
    rel = set(relevant)
    if not rel:
        return 0.0
    return len(rel & set(retrieved[:k])) / len(rel)


def reciprocal_rank(retrieved: Sequence[str], relevant: Iterable[str]) -> float:
    """Reciprocal rank of the first relevant id.

    Args:
        retrieved: Retrieved ids, best first.
        relevant: Relevant ids.

    Returns:
        ``1 / rank`` or 0.0 if no relevant id was retrieved.
    """
    rel = set(relevant)
    for i, doc in enumerate(retrieved, start=1):
        if doc in rel:
            return 1.0 / i
    return 0.0


def summarize(
    runs: Sequence[Mapping[str, object]], ks: Sequence[int] = (1, 3, 5, 10)
) -> dict[str, float | int]:
    """Average metrics over queries.

    Args:
        runs: One mapping per query with ``retrieved`` (list of ids) and ``relevant`` (list of
            ids). Queries with no relevant ids are skipped.
        ks: Cut-offs for Recall@k.

    Returns:
        ``{"n": ..., "recall@1": ..., ..., "mrr": ...}``.
    """
    scored = [r for r in runs if r.get("relevant")]
    out: dict[str, float | int] = {"n": len(scored)}
    if not scored:
        return out
    for k in ks:
        out[f"recall@{k}"] = fmean(
            recall_at_k(list(r["retrieved"]), list(r["relevant"]), k)  # type: ignore[call-overload]
            for r in scored
        )
    out["mrr"] = fmean(
        reciprocal_rank(list(r["retrieved"]), list(r["relevant"]))  # type: ignore[call-overload]
        for r in scored
    )
    return out
