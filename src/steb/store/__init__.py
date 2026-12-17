"""Persistence: the SQLite store is the source of truth for records, occurrences and fixes.

:mod:`~steb.store.models` defines the data model; :mod:`~steb.store.sqlite` implements storage
with deduplication, fix linking, deletes, the FTS5 (BM25) index kept in sync by triggers, and
the embeddings table used by dense retrieval.
"""
