"""The ingestion pipeline: raw error text -> redacted, parsed, normalized, fingerprinted draft.

``redact -> parse -> normalize -> fingerprint -> content hash``. Redaction always runs first, so
every derived field is computed from redacted text. The same function serves captured errors
(Phase 1) and external knowledge-base documents (Phase 3).
"""

from __future__ import annotations

import getpass
from collections.abc import Iterable

from steb.ingest.fingerprint import content_hash, fingerprint
from steb.ingest.normalize import message_template, normalize_text
from steb.ingest.parse import ParsedError, parse_error
from steb.ingest.redact import redact
from steb.store.models import CaptureContext, RecordDraft, Source

__all__ = ["process", "local_identity_literals"]


def local_identity_literals() -> list[str]:
    """Return strings that identify the local user and should be redacted everywhere.

    Returns:
        The login name, if it can be determined.
    """
    try:
        return [getpass.getuser()]
    except Exception:  # pragma: no cover - depends on the environment
        return []


def process(
    raw_text: str,
    context: CaptureContext | None = None,
    *,
    source: Source = Source.CAPTURED,
    project: str | None = None,
    extra_literals: Iterable[str] = (),
    title: str | None = None,
    url: str | None = None,
    solution: str | None = None,
    external_id: str | None = None,
    tags: Iterable[str] = (),
) -> tuple[RecordDraft, ParsedError]:
    """Turn raw error text into a :class:`RecordDraft`.

    Args:
        raw_text: The error text exactly as captured or pasted.
        context: Occurrence context (captured errors). Its ``language`` is used when the parser
            cannot tell.
        source: Where the text comes from.
        project: Project name; defaults to ``context.project`` (or empty).
        extra_literals: Extra exact strings to redact (e.g. the local user name).
        title: Title of an external document.
        url: URL of an external document.
        solution: Solution text of an external document (redacted too).
        external_id: Identifier of an external document.
        tags: Tags of an external document.

    Returns:
        The draft and the parsed error it was built from.
    """
    red = redact(raw_text, extra_literals)
    parsed = parse_error(red.text)
    language = parsed.language
    if language == "unknown" and context is not None and context.language != "unknown":
        language = context.language
        parsed = ParsedError(
            language, parsed.exception_type, parsed.message, parsed.frames, parsed.chain, parsed.raw
        )
    normalized = normalize_text(red.text)
    lib = parsed.innermost_library_frame
    library = parsed.libraries[-1] if parsed.libraries else None
    if library is None and lib is not None and lib.package and ":" not in lib.package:
        library = lib.package
    redacted_solution = redact(solution, extra_literals).text if solution else None
    redactions = red.total
    draft = RecordDraft(
        source=source,
        project=project if project is not None else (context.project if context else ""),
        fingerprint=fingerprint(parsed),
        exception_type=parsed.exception_type,
        message=parsed.message,
        message_template=message_template(parsed.message),
        raw_text=red.text,
        normalized_text=normalized,
        language=language,
        library=library,
        packages=dict(context.packages) if context else {},
        content_hash=content_hash(normalized + (redacted_solution or "")),
        title=redact(title, extra_literals).text if title else None,
        url=url,
        solution=redacted_solution,
        external_id=external_id,
        tags=list(tags),
        context=context,
        redactions=redactions,
    )
    return draft, parsed
