"""Ingestion pipeline: turn raw error text into clean, deduplicated record drafts.

``redact -> parse -> normalize -> fingerprint -> content hash`` (:mod:`~steb.ingest.pipeline`):

* :mod:`~steb.ingest.redact` - secret / PII redaction, always first;
* :mod:`~steb.ingest.parse` - Python, pytest, Node.js and generic error parsers;
* :mod:`~steb.ingest.normalize` - retrieval text and message templates;
* :mod:`~steb.ingest.fingerprint` - stable grouping key.

External corpora (Stack Overflow, GitHub issues; Phase 3) reuse the same pipeline.
"""
