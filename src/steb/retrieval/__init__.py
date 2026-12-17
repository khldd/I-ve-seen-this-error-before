"""Retrieval: exact fingerprint match, BM25, dense embeddings, RRF fusion and reranking.

:class:`steb.retrieval.hybrid.Retriever` is the entry point. Metadata filters (language,
library, project, source, status) and version awareness are applied there.
:mod:`~steb.retrieval.benchmark` and :mod:`~steb.retrieval.metrics` implement the retrieval
benchmark (Recall@k, MRR, ablations).
"""
