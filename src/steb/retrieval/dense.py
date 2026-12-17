"""Dense retrieval: embeddings stored in SQLite, exact cosine search with NumPy.

Embeddings are kept in the ``embeddings`` table next to the records (one row per record, model
and text mode). :meth:`DenseIndex.sync` embeds records that are new or whose ``updated_at``
changed; deleted records disappear through ``ON DELETE CASCADE``. Search is brute-force cosine
similarity over a cached matrix, which is exact and fast for a personal memory plus a knowledge
base of tens of thousands of records, and safe when several processes (CLI, MCP server, web UI)
open the same database at once.

Two embedders are provided: :class:`SentenceTransformerEmbedder` (the real one) and
:class:`HashingEmbedder`, a dependency-free bag-of-words hasher used in tests and as an offline
fallback.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np

from steb.retrieval.text import TextMode, record_text
from steb.store.sqlite import Store

__all__ = [
    "Embedder",
    "SentenceTransformerEmbedder",
    "HashingEmbedder",
    "DenseIndex",
]


class Embedder(Protocol):
    """Anything that turns texts into L2-normalized vectors."""

    name: str

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        """Embed stored documents."""
        ...

    def embed_query(self, text: str) -> np.ndarray:
        """Embed one query."""
        ...


class SentenceTransformerEmbedder:
    """A sentence-transformers model (loaded lazily on first use).

    Args:
        model_name: Hugging Face model id or local path (e.g. a fine-tuned model directory).
        device: Torch device; ``None`` lets sentence-transformers choose.
        batch_size: Encoding batch size.
    """

    def __init__(self, model_name: str, device: str | None = None, batch_size: int = 32) -> None:
        """Remember the configuration; the model is loaded on first use."""
        self.name = model_name
        self.device = device
        self.batch_size = batch_size
        self._model: Any = None

    @property
    def model(self) -> Any:
        """The loaded ``SentenceTransformer``."""
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.name, device=self.device)
        return self._model

    def _encode(self, texts: Sequence[str]) -> np.ndarray:
        vecs = self.model.encode(
            list(texts),
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.asarray(vecs, dtype=np.float32)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        """Embed stored documents.

        Args:
            texts: Document texts.

        Returns:
            Array of shape ``(len(texts), dim)``.
        """
        return self._encode(texts)

    def embed_query(self, text: str) -> np.ndarray:
        """Embed one query.

        Args:
            text: Query text.

        Returns:
            Vector of shape ``(dim,)``.
        """
        return self._encode([text])[0]


_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]+|\d+")


class HashingEmbedder:
    """Deterministic hashed bag of words + character trigrams (no model download).

    Good enough for tests and as an offline fallback; not a substitute for a real model.

    Args:
        dim: Vector dimension.
    """

    def __init__(self, dim: int = 512) -> None:
        """Create the embedder."""
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        tokens = [t.lower() for t in _TOKEN.findall(text)]
        feats = tokens + [t[i : i + 3] for t in tokens for i in range(max(len(t) - 2, 0))]
        for feat in feats:
            h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else v

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        """Embed documents.

        Args:
            texts: Texts.

        Returns:
            Array of shape ``(len(texts), dim)``.
        """
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack([self._vec(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        """Embed one query.

        Args:
            text: Query text.

        Returns:
            Vector of shape ``(dim,)``.
        """
        return self._vec(text)


class DenseIndex:
    """Embeddings for one (embedder, text mode) pair, stored in the steb database.

    Args:
        store: The store.
        embedder: The embedding model.
        mode: Text mode used to build document texts.
    """

    def __init__(self, store: Store, embedder: Embedder, mode: TextMode = "normalized") -> None:
        """Bind the index to a store and an embedder."""
        self.store = store
        self.embedder = embedder
        self.mode = mode
        self._cache_key: tuple[int, str] | None = None
        self._ids: np.ndarray = np.zeros(0, dtype=np.int64)
        self._matrix: np.ndarray = np.zeros((0, 0), dtype=np.float32)

    def stale_ids(self) -> list[int]:
        """Ids of records whose embedding is missing or out of date.

        Returns:
            Record ids.
        """
        rows = self.store.conn.execute(
            """
            SELECT r.id FROM records r
            LEFT JOIN embeddings e
              ON e.record_id = r.id AND e.model = ? AND e.text_mode = ?
            WHERE e.record_id IS NULL OR e.updated_at != r.updated_at
            ORDER BY r.id
            """,
            (self.embedder.name, self.mode),
        )
        return [int(r[0]) for r in rows]

    def sync(self, batch_size: int = 64) -> int:
        """Embed every new or changed record.

        Args:
            batch_size: Records embedded per batch.

        Returns:
            Number of records (re-)embedded.
        """
        stale = self.stale_ids()
        for start in range(0, len(stale), batch_size):
            chunk = stale[start : start + batch_size]
            records = self.store.get_many(chunk)
            ids = [i for i in chunk if i in records]
            texts = [record_text(records[i], self.mode) for i in ids]
            vecs = self.embedder.embed_documents(texts)
            with self.store.conn:
                self.store.conn.executemany(
                    "INSERT OR REPLACE INTO embeddings "
                    "(record_id, model, text_mode, updated_at, dim, vector) VALUES (?,?,?,?,?,?)",
                    [
                        (
                            i,
                            self.embedder.name,
                            self.mode,
                            records[i].updated_at,
                            int(v.shape[0]),
                            np.asarray(v, dtype=np.float32).tobytes(),
                        )
                        for i, v in zip(ids, vecs, strict=True)
                    ],
                )
        return len(stale)

    def _load(self) -> None:
        key_row = self.store.conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM embeddings "
            "WHERE model = ? AND text_mode = ?",
            (self.embedder.name, self.mode),
        ).fetchone()
        key = (int(key_row[0]), str(key_row[1]))
        if key == self._cache_key:
            return
        rows = self.store.conn.execute(
            "SELECT record_id, vector FROM embeddings WHERE model = ? AND text_mode = ? "
            "ORDER BY record_id",
            (self.embedder.name, self.mode),
        ).fetchall()
        self._ids = np.array([int(r[0]) for r in rows], dtype=np.int64)
        self._matrix = (
            np.stack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
            if rows
            else np.zeros((0, 0), dtype=np.float32)
        )
        self._cache_key = key

    def search(
        self, text: str, *, limit: int = 50, allowed_ids: set[int] | None = None
    ) -> list[tuple[int, float]]:
        """Return the records most similar to ``text``.

        Args:
            text: Query text.
            limit: Maximum number of results.
            allowed_ids: Restrict results to these ids (metadata filters).

        Returns:
            ``(record_id, cosine_similarity)`` pairs, best first.
        """
        self._load()
        if self._matrix.size == 0:
            return []
        q = self.embedder.embed_query(text).astype(np.float32)
        sims = self._matrix @ q
        if allowed_ids is not None:
            mask = np.isin(self._ids, np.fromiter(allowed_ids, dtype=np.int64))
            sims = np.where(mask, sims, -np.inf)
        n = min(limit, int(np.isfinite(sims).sum()))
        if n <= 0:
            return []
        top = np.argpartition(-sims, n - 1)[:n]
        top = top[np.argsort(-sims[top], kind="stable")]
        return [(int(self._ids[i]), float(sims[i])) for i in top]
