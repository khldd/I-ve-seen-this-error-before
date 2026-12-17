"""BM25 retrieval over the SQLite FTS5 index.

The FTS5 table ``records_fts`` mirrors the records table through triggers (see
:mod:`steb.store.sqlite`), so the lexical index can never drift from the source of truth. FTS5's
built-in ``bm25()`` ranking function is used with per-column weights; the exception type gets the
highest weight because it is the most discriminative token of an error.
"""

from __future__ import annotations

import re
from typing import Any

from steb.retrieval.text import TextMode
from steb.store.sqlite import Store

__all__ = ["bm25_search", "query_terms"]

# Placeholders produced by redaction / normalization and very common traceback words.
_STOP_WORDS = """
    a an and are as at be by call file for from in is it last line most not of on or recent the
    to traceback with n num str path user redacted time addr uuid tmp hex module self return
    none py js
"""
_STOP = set(_STOP_WORDS.split())
_TERM = re.compile(r"[A-Za-z_][A-Za-z0-9_]+")
_MAX_TERMS = 48

# Column order of records_fts: exception_type, title, library, solution, normalized_text, raw_text
_WEIGHTS = "3.0, 1.5, 1.0, 0.5, 1.0, 1.0"
_COLUMNS: dict[str, str] = {
    "normalized": "{exception_type title library solution normalized_text}",
    "raw": "{title solution raw_text}",
}


def query_terms(text: str) -> list[str]:
    """Extract distinct search terms from a query text, in order of appearance.

    Dotted names are split (``json.decoder.JSONDecodeError`` -> ``json``, ``decoder``,
    ``JSONDecodeError``) because the FTS tokenizer splits them too.

    Args:
        text: Query text.

    Returns:
        Up to 48 lower-cased terms without stop words and placeholders.
    """
    seen: dict[str, None] = {}
    for m in _TERM.finditer(text):
        term = m.group(0).lower()
        if term in _STOP or len(term) < 2 or term.strip("_") == "":
            continue
        seen.setdefault(term, None)
        if len(seen) >= _MAX_TERMS:
            break
    return list(seen)


def _match_expression(terms: list[str], mode: TextMode) -> str:
    quoted = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
    return f"{_COLUMNS[mode]} : ({quoted})"


def bm25_search(
    store: Store,
    text: str,
    *,
    limit: int = 50,
    mode: TextMode = "normalized",
    allowed_ids: set[int] | None = None,
) -> list[tuple[int, float]]:
    """Run a BM25 query.

    Args:
        store: The store (its connection holds the FTS index).
        text: Query text (see :func:`steb.retrieval.text.analyze_query`).
        limit: Maximum number of results.
        mode: Which columns to search (``normalized`` or ``raw``).
        allowed_ids: Restrict results to these record ids (metadata filters).

    Returns:
        ``(record_id, score)`` pairs, best first; higher scores are better.
    """
    terms = query_terms(text)
    if not terms or (allowed_ids is not None and not allowed_ids):
        return []
    sql = (
        f"SELECT rowid, bm25(records_fts, {_WEIGHTS}) AS s FROM records_fts "
        "WHERE records_fts MATCH ? ORDER BY s LIMIT ?"
    )
    # Over-fetch when filtering in Python.
    fetch = limit if allowed_ids is None else max(limit * 10, 500)
    params: list[Any] = [_match_expression(terms, mode), fetch]
    rows = store.conn.execute(sql, params).fetchall()
    out: list[tuple[int, float]] = []
    for rowid, score in rows:
        if allowed_ids is not None and int(rowid) not in allowed_ids:
            continue
        out.append((int(rowid), -float(score)))
        if len(out) >= limit:
            break
    return out
