"""Stable fingerprints for grouping repeated occurrences of the same error.

Inspired by Sentry's issue grouping, the fingerprint is a hash over the parts of an error that
stay the same when the same bug happens again:

* the language,
* the exception type,
* the message template (see :func:`steb.ingest.normalize.message_template`),
* the innermost *library* frame (package, file and function), when there is one.

User frames (file names, function names, line numbers in your own code) are deliberately left
out: they change with every refactor and every variant of the same bug, and they would split one
recurring problem into many records. The innermost library frame is kept because it pins down
*where inside the library* the error surfaced, which also makes fingerprints version-aware: a
different library version often raises from a different internal function.
"""

from __future__ import annotations

import hashlib

from steb.ingest.normalize import message_template, shorten_path
from steb.ingest.parse import ParsedError

__all__ = ["fingerprint", "fingerprint_parts", "content_hash"]

FINGERPRINT_VERSION = 1
"""Bump when the fingerprint recipe changes (stored records then need re-fingerprinting)."""


def fingerprint_parts(parsed: ParsedError) -> list[str]:
    """Return the human-readable components that go into the fingerprint.

    Args:
        parsed: The parsed (redacted) error.

    Returns:
        ``[version, language, exception_type, template]`` plus a library frame component when
        the error has library frames.
    """
    parts = [
        f"v{FINGERPRINT_VERSION}",
        parsed.language,
        parsed.exception_type,
        message_template(parsed.message),
    ]
    lib = parsed.innermost_library_frame
    if lib is not None:
        parts.append(f"{lib.package}|{shorten_path(lib.file)}|{lib.function or ''}")
    return parts


def fingerprint(parsed: ParsedError) -> str:
    """Compute the 16-hex-character fingerprint of an error.

    Args:
        parsed: The parsed (redacted) error.

    Returns:
        A short, stable hex digest.
    """
    joined = "\x1f".join(fingerprint_parts(parsed))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def content_hash(text: str) -> str:
    """Hash arbitrary text content (used to detect changed documents during re-ingestion).

    Args:
        text: The text to hash.

    Returns:
        The full SHA-256 hex digest.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
