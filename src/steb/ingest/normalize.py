"""Normalization of error text: remove the noise that differs between two hits of the same bug.

Two levels are provided:

* :func:`normalize_text` produces the *retrieval text*: still readable, but absolute paths are
  shortened (to the part after ``site-packages`` / ``node_modules``, else the file name), and line
  numbers, memory addresses, UUIDs, timestamps, temporary names and long numbers become
  placeholders. This is what BM25 and the embedding model see.
* :func:`message_template` turns a single exception message into a *template* for
  fingerprinting. On top of :func:`normalize_text` it replaces numbers and quoted literals that are
  *values* (contain spaces, punctuation, digits only, ...) with ``<NUM>`` / ``<STR>``. Quoted
  *identifiers* (``'DataFrame'``, ``'append'``, ``'pandas'``) are kept, because they usually carry
  the meaning of the error: ``'list' object has no attribute 'foo'`` and ``'DataFrame' object has
  no attribute 'append'`` are different bugs.
"""

from __future__ import annotations

import re

__all__ = ["normalize_text", "message_template", "shorten_path"]

_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_ISO_TS = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
)
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\b")
_HEX_ADDR = re.compile(r"\b0x[0-9a-fA-F]{4,}\b")
_LONG_HEX = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{12,}\b")  # hashes, ids
_TMP_NAME = re.compile(r"\btmp[A-Za-z0-9_-]{4,}\b")
_LONG_NUM = re.compile(r"(?<![\w.<])\d{5,}(?![\w.])")

_QUOTED_PATH = re.compile(r"(?P<q>[\"'])(?P<path>(?:[A-Za-z]:[\\/]|\\\\|/)[^\"'\n]*)(?P=q)")
_BARE_WIN_PATH = re.compile(r"(?<![\w<])[A-Za-z]:[\\/][^\s\"'<>|*?(),]*")
_BARE_POSIX_PATH = re.compile(r"(?<![\w.<>:/])/(?:[^/\s\"'(),:]+/)+[^/\s\"'(),:]*")

_PY_LINE = re.compile(r"\bline \d+\b")
_FILE_LINE_COL = re.compile(r"(\.\w{1,5}|<N>|>):\d+(?::\d+)?\b")
_MARKERS = re.compile(r"^\s*[\^~]+\s*$", re.MULTILINE)
_BLANKS = re.compile(r"\n{3,}")

_LIB_ROOT = re.compile(r"(?i)(?:site-packages|dist-packages|node_modules)[\\/](?P<rest>.+)$")


def shorten_path(path: str) -> str:
    """Shorten an absolute path to its stable part.

    Library paths keep the part after ``site-packages`` / ``dist-packages`` / ``node_modules``
    (``pandas/core/frame.py``); every other path is reduced to its file name.

    Args:
        path: A file system path in Windows or POSIX form.

    Returns:
        The shortened path, always with forward slashes.
    """
    path = path.rstrip("\\/")
    m = _LIB_ROOT.search(path)
    if m:
        return m.group("rest").replace("\\", "/")
    parts = re.split(r"[\\/]+", path)
    return parts[-1] if parts and parts[-1] else "<PATH>"


def _shorten_match(m: re.Match[str]) -> str:
    return shorten_path(m.group(0))


def normalize_text(text: str) -> str:
    """Normalize error text for retrieval.

    Args:
        text: Redacted error text (a full traceback or a single message).

    Returns:
        The text with volatile details replaced by placeholders, trailing whitespace stripped and
        caret marker lines removed.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _UUID.sub("<UUID>", text)
    text = _ISO_TS.sub("<TIME>", text)
    text = _CLOCK.sub("<TIME>", text)
    text = _HEX_ADDR.sub("<ADDR>", text)
    text = _QUOTED_PATH.sub(
        lambda m: f"{m.group('q')}{shorten_path(m.group('path'))}{m.group('q')}", text
    )
    text = _BARE_WIN_PATH.sub(_shorten_match, text)
    text = _BARE_POSIX_PATH.sub(_shorten_match, text)
    text = _TMP_NAME.sub("<TMP>", text)
    text = _LONG_HEX.sub("<HEX>", text)
    text = _PY_LINE.sub("line <N>", text)
    text = _FILE_LINE_COL.sub(lambda m: f"{m.group(1)}:<N>", text)
    text = _LONG_NUM.sub("<NUM>", text)
    text = _MARKERS.sub("", text)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = _BLANKS.sub("\n\n", text)
    return text.strip()


_QUOTED = re.compile(r"(?P<q>['\"`])(?P<body>[^'\"`\n]*)(?P=q)")
_IDENTIFIER = re.compile(r"^[A-Za-z_][\w.:/-]{0,60}$")
_NUMBER = re.compile(r"(?<![\w<])[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?(?![\w>])")
_SPACES = re.compile(r"\s+")
_MAX_TEMPLATE = 300


def _template_literal(m: re.Match[str]) -> str:
    body = m.group("body")
    if body.startswith("<") and body.endswith(">"):
        return m.group(0)  # already a placeholder
    if _IDENTIFIER.match(body):
        return m.group(0)
    return "<STR>"


def message_template(message: str) -> str:
    """Turn an exception message into a template for fingerprinting.

    Args:
        message: The exception message (redacted).

    Returns:
        The single-line template: normalized, value literals and numbers replaced, whitespace
        collapsed, truncated to 300 characters.
    """
    first = message.strip().split("\n", 1)[0]
    text = normalize_text(first)
    text = _QUOTED.sub(_template_literal, text)
    text = _NUMBER.sub("<NUM>", text)
    text = _SPACES.sub(" ", text).strip()
    return text[:_MAX_TEMPLATE]
