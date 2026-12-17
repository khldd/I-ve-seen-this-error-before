"""Optional cross-encoder reranking of fused candidates.

A cross-encoder reads the query and a candidate together, which is slower than bi-encoder
retrieval but more accurate, so it is only applied to the top candidates after fusion. Scores
are mapped to ``[0, 1]`` with a sigmoid so the agent can threshold them.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Protocol

__all__ = ["Reranker", "CrossEncoderReranker", "OverlapReranker"]


class Reranker(Protocol):
    """Scores (query, document) pairs; higher is more relevant, in ``[0, 1]``."""

    name: str

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        """Score each document against the query."""
        ...


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


class CrossEncoderReranker:
    """A sentence-transformers ``CrossEncoder`` (loaded lazily).

    Args:
        model_name: Hugging Face model id or local path.
        device: Torch device; ``None`` lets sentence-transformers choose.
    """

    def __init__(self, model_name: str, device: str | None = None) -> None:
        """Remember the configuration; the model is loaded on first use."""
        self.name = model_name
        self.device = device
        self._model: Any = None

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        """Score documents with the cross-encoder.

        Args:
            query: Query text.
            documents: Candidate texts.

        Returns:
            One probability-like score per document.
        """
        if not documents:
            return []
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.name, device=self.device)
        raw = self._model.predict([(query, d) for d in documents], show_progress_bar=False)
        return [_sigmoid(float(x)) for x in raw]


class OverlapReranker:
    """Token-overlap reranker (Jaccard), a dependency-free stand-in for tests."""

    name = "overlap"

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        """Jaccard similarity between token sets.

        Args:
            query: Query text.
            documents: Candidate texts.

        Returns:
            One score in ``[0, 1]`` per document.
        """
        q = set(query.lower().split())
        out = []
        for d in documents:
            t = set(d.lower().split())
            out.append(len(q & t) / len(q | t) if q | t else 0.0)
        return out
