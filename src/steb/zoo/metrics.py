"""Retrieval metrics, as implemented in the course lab (``03-benchmarking_retrieval``).

``precision`` and ``recall`` are the lab's functions. ``reciprocal_rank`` is added for MRR,
and ``evaluate`` runs a retrieval strategy over the whole question set.

For one question: ``q_rels`` is the list of relevant record ids (from ``qrels.json``) and
``q_ret`` is the ranked list of ids the strategy returned.
"""

from collections import defaultdict
from collections.abc import Callable, Sequence

Retriever = Callable[[str], list[str]]
KS = (1, 3, 5)


def precision(k: int, q_rels: Sequence[str], q_ret: Sequence[str]) -> float:
    """Share of the first ``k`` results that are relevant (the lab's definition)."""
    count = sum(1 for doc in q_ret[:k] if doc in q_rels)
    return count / k


def recall(k: int, q_rels: Sequence[str], q_ret: Sequence[str]) -> float:
    """Share of the relevant records found in the first ``k`` results."""
    count = sum(1 for doc in q_ret[:k] if doc in q_rels)
    return count / len(q_rels) if q_rels else 0


def reciprocal_rank(q_rels: Sequence[str], q_ret: Sequence[str]) -> float:
    """``1 / rank`` of the first relevant result, or 0 if none was returned."""
    for rank, doc in enumerate(q_ret, start=1):
        if doc in q_rels:
            return 1 / rank
    return 0.0


def _average(rows: list[dict[str, float]]) -> dict[str, float]:
    """Average each metric over the rows of one group."""
    return {name: round(sum(r[name] for r in rows) / len(rows), 4) for name in rows[0]}


def evaluate(
    retriever: Retriever,
    questions: list[dict[str, object]],
    qrels: dict[str, list[str]],
    ks: Sequence[int] = KS,
) -> dict[str, object]:
    """Run a retrieval strategy over the question set and compute the metrics.

    Answerable questions give Recall@k, Precision@k and MRR, overall and grouped by variant
    and by category. Unanswerable questions give the false accept rate: the share for which
    the strategy returned something although the memory holds no answer.

    Args:
        retriever: Takes an error text, returns ranked record ids.
        questions: The question set.
        qrels: The relevance judgments.
        ks: The cut-offs for Recall@k and Precision@k.

    Returns:
        A JSON-friendly dictionary with the counts and the metrics.
    """
    rows: list[tuple[dict[str, object], dict[str, float]]] = []
    false_accepts = 0
    unanswerable = 0
    for question in questions:
        q_rels = qrels[str(question["query_id"])]
        q_ret = retriever(str(question["question"]))
        if not q_rels:
            unanswerable += 1
            false_accepts += 1 if q_ret else 0
            continue
        scores = {"mrr": reciprocal_rank(q_rels, q_ret)}
        for k in ks:
            scores[f"recall@{k}"] = recall(k, q_rels, q_ret)
            scores[f"precision@{k}"] = precision(k, q_rels, q_ret)
        rows.append((question, scores))

    by_variant: dict[str, list[dict[str, float]]] = defaultdict(list)
    by_category: dict[str, list[dict[str, float]]] = defaultdict(list)
    for question, scores in rows:
        by_variant[str(question["variant"])].append(scores)
        by_category[str(question["category"])].append(scores)

    return {
        "n_answerable": len(rows),
        "n_unanswerable": unanswerable,
        "overall": _average([scores for _, scores in rows]),
        "by_variant": {name: _average(group) for name, group in sorted(by_variant.items())},
        "by_category": {name: _average(group) for name, group in sorted(by_category.items())},
        "false_accept_rate": round(false_accepts / unanswerable, 4) if unanswerable else None,
    }
