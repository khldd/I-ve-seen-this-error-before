"""Secret redaction applied to every piece of text before it is stored, embedded or sent anywhere.

Redaction is the first step of the ingestion pipeline: parsing, normalization and fingerprinting
only ever see redacted text, so a secret can't leak through a derived field either.

Each rule is a named regular expression. Matches are replaced with ``<REDACTED:kind>`` (or
``<USER>`` for home-directory user names) so the text keeps its shape and stays readable. Rules
never match their own placeholders, so :func:`redact` is idempotent.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

__all__ = ["RedactionResult", "redact", "RULE_NAMES"]


@dataclass(frozen=True)
class RedactionResult:
    """The redacted text plus how many replacements each rule made.

    Attributes:
        text: Text with every detected secret replaced by a placeholder.
        counts: Number of replacements per rule name (rules with no match are omitted).
    """

    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        """Total number of replacements across all rules."""
        return sum(self.counts.values())


def _tag(kind: str) -> str:
    return f"<REDACTED:{kind}>"


# A replacement is either a fixed string or a function of the match.
_Replacement = str | Callable[[re.Match[str]], str]

# Names that mark the value of an assignment as a secret (``password=...``, ``"api_key": "..."``).
_SECRET_NAME = (
    r"[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key"
    r"|credentials?|client[_-]?secret)[\w.-]*"
)

# Ordered: specific token formats first, generic patterns last.
_RULES: list[tuple[str, re.Pattern[str], _Replacement]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        _tag("private_key"),
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),
        _tag("jwt"),
    ),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"), _tag("anthropic_key")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}"), _tag("openai_key")),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})"),
        _tag("github_token"),
    ),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), _tag("slack_token")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), _tag("aws_access_key")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), _tag("google_api_key")),
    (
        "bearer_token",
        re.compile(r"\b([Bb]earer)\s+(?!<REDACTED)[A-Za-z0-9._~+/=-]{8,}"),
        lambda m: f"{m.group(1)} {_tag('bearer_token')}",
    ),
    (
        "url_credentials",
        re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*://)(?!<REDACTED)[^/\s:@]+:[^/\s@]+@"),
        lambda m: f"{m.group(1)}{_tag('url_credentials')}@",
    ),
    (
        "secret_assignment",
        re.compile(
            rf"(?i)\b({_SECRET_NAME})(\s*[\"']?\s*[:=]\s*)([\"']?)(?!<REDACTED)([^\s\"',;&]{{3,}})",
        ),
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{_tag('secret')}",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
        _tag("email"),
    ),
    (
        "home_user",
        re.compile(r"(?i)\b([a-z]:(?:\\\\|\\|/)+users(?:\\\\|\\|/)+)(?!<USER>)([^\\/\s\"'<>]+)"),
        lambda m: f"{m.group(1)}<USER>",
    ),
    (
        "home_user",
        re.compile(r"((?<![\w.])/(?:home|Users)/)(?!<USER>)([^/\s\"'<>]+)"),
        lambda m: f"{m.group(1)}<USER>",
    ),
]

RULE_NAMES: tuple[str, ...] = tuple(dict.fromkeys(name for name, _, _ in _RULES))
"""Names of all redaction rules, in application order."""


def redact(text: str, extra_literals: Iterable[str] = ()) -> RedactionResult:
    """Replace secrets and personal identifiers in ``text`` with placeholders.

    Args:
        text: Raw text, e.g. a captured stderr or a stored diff.
        extra_literals: Additional exact strings to remove, e.g. the local user name. Strings
            shorter than 4 characters are ignored to avoid destroying ordinary words.

    Returns:
        A :class:`RedactionResult` with the redacted text and per-rule replacement counts.
    """
    counts: Counter[str] = Counter()
    for name, pattern, replacement in _RULES:
        text, n = pattern.subn(replacement, text)
        if n:
            counts[name] += n
    for literal in extra_literals:
        if len(literal) < 4:
            continue
        pattern = re.compile(rf"(?<![\w-]){re.escape(literal)}(?![\w-])", re.IGNORECASE)
        text, n = pattern.subn("<USER>", text)
        if n:
            counts["literal"] += n
    return RedactionResult(text=text, counts=dict(counts))
