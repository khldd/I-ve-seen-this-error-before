"""Baseline retrieval strategies: exact matching, from the weakest to the one steb uses today.

All three return the id of at most one record (as text), so they show exactly what exact
matching can and cannot do before the real retrievers (BM25, dense, hybrid) arrive in Phase 4.

    * ``raw_text``: the query must be identical to a stored error text;
    * ``normalized_text``: identical after redaction and normalization;
    * ``fingerprint``: same fingerprint (exception type, message template, identifying frames).
"""

from steb.ingest.fingerprint import fingerprint
from steb.ingest.normalize import normalize
from steb.ingest.redact import redact
from steb.store.database import ErrorStore
from steb.zoo.metrics import Retriever

_ALL_ERRORS = 1_000_000


def make_baselines(store: ErrorStore) -> dict[str, Retriever]:
    """Build the three exact-match strategies over a memory.

    Args:
        store: The memory to search.

    Returns:
        ``{strategy name: retriever}``.
    """
    errors = store.list_errors(limit=_ALL_ERRORS)
    raw_index = {
        occurrence.redacted_text: str(error.id)
        for error in errors
        for occurrence in store.occurrences_for(error.id)
    }
    normalized_index = {error.normalized_text: str(error.id) for error in errors}

    def raw_text(query: str) -> list[str]:
        found = raw_index.get(query)
        return [found] if found else []

    def normalized_text(query: str) -> list[str]:
        found = normalized_index.get(normalize(redact(query)))
        return [found] if found else []

    def by_fingerprint(query: str) -> list[str]:
        stored = store.find_by_fingerprint(fingerprint(normalize(redact(query))))
        return [str(stored.id)] if stored else []

    return {
        "raw_text": raw_text,
        "normalized_text": normalized_text,
        "fingerprint": by_fingerprint,
    }
