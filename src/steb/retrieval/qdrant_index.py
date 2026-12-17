"""Qdrant vector retrieval backend for STEB."""

from __future__ import annotations

import numpy as np

from qdrant_client import QdrantClient, models

from steb.retrieval.dense import DenseIndex, Embedder
from steb.retrieval.text import TextMode
from steb.store.sqlite import Store


class QdrantIndex(DenseIndex):
    """Qdrant-backed cosine similarity search.

    SQLite remains the persistent source of embeddings.
    Qdrant manages the searchable vector collection.
    """

    def __init__(
        self,
        store: Store,
        embedder: Embedder,
        mode: TextMode = "normalized",
    ) -> None:

        super().__init__(store, embedder, mode)

        self.client = QdrantClient(location=":memory:")
        self.collection_name = "steb_vectors"

        self._snapshot = None

    def _refresh_collection(self) -> None:
        """Synchronize the Qdrant collection with SQLite."""

        rows = self.store.conn.execute(
            """
            SELECT record_id, updated_at, vector
            FROM embeddings
            WHERE model = ? AND text_mode = ?
            ORDER BY record_id
            """,
            (self.embedder.name, self.mode),
        ).fetchall()

        snapshot = tuple(
            (int(row[0]), str(row[1]), bytes(row[2]))
            for row in rows
        )

        if snapshot == self._snapshot:
            return

        if self.client.collection_exists(
            self.collection_name
        ):
            self.client.delete_collection(
                self.collection_name
            )

        if not rows:
            self._snapshot = snapshot
            return

        dimension = len(
            np.frombuffer(
                rows[0][2],
                dtype=np.float32,
            )
        )

        self.client.create_collection(
            collection_name=self.collection_name,
            vectors_config=models.VectorParams(
                size=dimension,
                distance=models.Distance.COSINE,
            ),
        )

        points = []

        for row in rows:

            record_id = int(row[0])

            vector = np.frombuffer(
                row[2],
                dtype=np.float32,
            ).tolist()

            points.append(
                models.PointStruct(
                    id=record_id,
                    vector=vector,
                    payload={
                        "record_id": record_id,
                        "embedding_model": self.embedder.name,
                        "text_mode": self.mode,
                    },
                )
            )

        # Insert vectors in batches.

        batch_size = 128

        for start in range(
            0,
            len(points),
            batch_size,
        ):
            self.client.upsert(
                collection_name=self.collection_name,
                points=points[start:start + batch_size],
                wait=True,
            )

        self._snapshot = snapshot

    def sync(self, batch_size: int = 64) -> int:
        """Update embeddings and synchronize Qdrant."""

        updated = super().sync(
            batch_size=batch_size
        )

        self._refresh_collection()

        return updated

    def search(
        self,
        text: str,
        *,
        limit: int = 50,
        allowed_ids: set[int] | None = None,
    ) -> list[tuple[int, float]]:
        """Retrieve similar records using Qdrant."""

        if limit <= 0:
            return []

        if allowed_ids is not None and not allowed_ids:
            return []

        self._refresh_collection()

        if not self.client.collection_exists(
            self.collection_name
        ):
            return []

        query_vector = self.embedder.embed_query(
            text
        ).astype(np.float32).tolist()

        query_filter = None

        if allowed_ids is not None:

            query_filter = models.Filter(
                must=[
                    models.HasIdCondition(
                        has_id=sorted(allowed_ids)
                    )
                ]
            )

        response = self.client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=query_filter,
            limit=limit,
            with_payload=False,
            with_vectors=False,
        )

        return [
            (int(point.id), float(point.score))
            for point in response.points
        ]

    def close(self) -> None:
        """Release the Qdrant client."""

        self.client.close()