"""Build the texts that retrieval compares: one for each stored record, one for each query.

Queries go through the same pipeline as stored records (redact, parse, normalize, fingerprint),
so a pasted traceback and a stored traceback are compared on equal terms. Two *text modes* exist
for the raw-vs-normalized ablation:

* ``normalized`` (default): exception type + normalized message + title + library + the tail of
  the normalized traceback (+ the start of the solution for knowledge-base documents).
* ``raw``: the redacted but otherwise untouched text.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from steb.ingest.fingerprint import fingerprint
from steb.ingest.normalize import normalize_text
from steb.ingest.parse import ParsedError, parse_error
from steb.ingest.redact import redact
from steb.store.models import ErrorRecord

__all__ = ["TextMode", "QueryInfo", "analyze_query", "record_text", "TEXT_MODES"]

TextMode = Literal["normalized", "raw"]
TEXT_MODES: tuple[str, ...] = ("normalized", "raw")

_TAIL_CHARS = 1500
_SOLUTION_CHARS = 300


def _compose(
    exception_type: str, message: str, title: str | None, library: str | None, body: str
) -> str:
    head = f"{exception_type}: {message}" if exception_type else message
    parts = [head.strip()]
    if title:
        parts.append(title.strip())
    if library:
        parts.append(f"library: {library}")
    tail = body.strip()[-_TAIL_CHARS:]
    if tail and tail not in parts[0]:
        parts.append(tail)
    return "\n".join(p for p in parts if p)


def record_text(record: ErrorRecord, mode: TextMode = "normalized") -> str:
    """Text of a stored record used for embedding / reranking.

    Args:
        record: The stored record.
        mode: ``normalized`` or ``raw``.

    Returns:
        The text.
    """
    if mode == "raw":
        text = record.raw_text.strip()[-_TAIL_CHARS * 2 :]
        return "\n".join(x for x in (record.title, text) if x)
    message = normalize_text(record.message).split("\n", 1)[0] if record.message else ""
    text = _compose(
        record.exception_type, message, record.title, record.library, record.normalized_text
    )
    if record.solution:
        text += "\n" + normalize_text(record.solution)[:_SOLUTION_CHARS]
    return text


@dataclass(frozen=True)
class QueryInfo:
    """A query error, processed like a stored record.

    Attributes:
        redacted: The redacted query text.
        parsed: The parsed error.
        fingerprint: Its fingerprint (for exact matching).
        normalized: Normalized full text.
        text: Text for dense retrieval / reranking in the requested mode.
        bm25_text: Text BM25 terms are drawn from in the requested mode.
    """

    redacted: str
    parsed: ParsedError
    fingerprint: str
    normalized: str
    text: str
    bm25_text: str


def analyze_query(error_text: str, mode: TextMode = "normalized") -> QueryInfo:
    """Process a query error the same way stored records are processed.

    Args:
        error_text: Error text pasted by the user or sent by a tool.
        mode: Text mode (see module docstring).

    Returns:
        The :class:`QueryInfo`.
    """
    red = redact(error_text).text
    parsed = parse_error(red)
    normalized = normalize_text(red)
    if mode == "raw":
        text = red.strip()[-_TAIL_CHARS * 2 :]
        bm25 = text
    else:
        message = normalize_text(parsed.message).split("\n", 1)[0] if parsed.message else ""
        lib = parsed.libraries[-1] if parsed.libraries else None
        text = _compose(parsed.exception_type, message, None, lib, normalized)
        bm25 = text
    return QueryInfo(red, parsed, fingerprint(parsed), normalized, text, bm25)
