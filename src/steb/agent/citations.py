"""Citation extraction and verification.

Answers cite sources inline as ``[#12]`` (a record id; external knowledge-base documents are
records too, with a URL). Verification works sentence by sentence:

1. **Valid id** - every cited id must be one of the sources given to the generator.
2. **Support** - the sentence must be supported by at least one cited source. Support is
   measured lexically (share of the sentence's content words found in the source text) and,
   when an LLM judge is available, by asking it; either signal can accept a claim.
3. **Repair** - an uncited sentence that is clearly supported by one source gets that citation
   attached; an uncited, unsupported claim is dropped.

The answer is rebuilt from the sentences that survive. If none does, the agent abstains.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "CITATION",
    "extract_citations",
    "split_claims",
    "support_score",
    "source_text",
    "Verification",
    "verify_answer",
]

CITATION = re.compile(r"\[(?:record\s*)?#(\d+)\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z`\"'(\[])|\n+")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{2,}")
_STOP_WORDS = """
    the and for with that this you your was were are has have had not but from into when then
    than they them their there here also can could would should will may might its it's been
    being does did done use used using via per what which who how why last time before error
    errors fixed fix fixes record records seen hit
"""
_STOP = set(_STOP_WORDS.split())
SUPPORT_THRESHOLD = 0.35
REPAIR_THRESHOLD = 0.5
_MIN_CLAIM_WORDS = 4


def extract_citations(text: str) -> list[int]:
    """Return cited record ids in order of first appearance.

    Args:
        text: Answer text.

    Returns:
        Distinct record ids.
    """
    seen: dict[int, None] = {}
    for m in CITATION.finditer(text):
        seen.setdefault(int(m.group(1)), None)
    return list(seen)


def split_claims(text: str) -> list[str]:
    """Split an answer into sentences / bullet lines.

    Args:
        text: Answer text.

    Returns:
        Non-empty stripped pieces, in order.
    """
    return [p.strip() for p in _SENTENCE_SPLIT.split(text) if p and p.strip()]


def _content_words(text: str) -> set[str]:
    words = {w.lower().strip(".") for w in _WORD.findall(CITATION.sub(" ", text))}
    return {w for w in words if w not in _STOP and len(w) > 2}


def support_score(claim: str, source: str) -> float:
    """Share of the claim's content words that appear in the source.

    Args:
        claim: One sentence.
        source: Source text.

    Returns:
        A score in ``[0, 1]`` (1.0 for claims without content words).
    """
    words = _content_words(claim)
    if not words:
        return 1.0
    src = _content_words(source)
    # Allow prefix matches so "concatenate" supports "concatenating".
    hits = sum(1 for w in words if w in src or any(s.startswith(w[:6]) for s in src if len(w) > 6))
    return hits / len(words)


def source_text(hit: Mapping[str, Any]) -> str:
    """Flatten a hit (as returned by the tools) into the text a claim may be checked against.

    Args:
        hit: Serialized hit / record.

    Returns:
        The text.
    """
    parts: list[str] = [
        str(hit.get("headline") or ""),
        str(hit.get("title") or ""),
        str(hit.get("error") or ""),
        str(hit.get("solution") or ""),
        str(hit.get("project") or ""),
        str(hit.get("library") or ""),
        " ".join(f"{k} {v}" for k, v in (hit.get("packages") or {}).items()),
        " ".join(hit.get("version_notes") or []),
        f"seen {hit.get('occurrence_count')} times first {hit.get('first_seen')} "
        f"last {hit.get('last_seen')} status {hit.get('status')} source {hit.get('source')}",
        str(hit.get("url") or ""),
    ]
    for f in hit.get("fixes") or []:
        parts += [str(f.get(k) or "") for k in ("note", "commit", "url", "date", "diff")]
    return "\n".join(parts)


def _is_claim(sentence: str) -> bool:
    return len(_content_words(sentence)) >= _MIN_CLAIM_WORDS


@dataclass
class Verification:
    """Outcome of verifying an answer.

    Attributes:
        answer: The answer rebuilt from surviving sentences.
        kept: Number of sentences kept.
        dropped: Sentences removed, with the reason.
        repaired: Sentences that received a citation automatically.
        invalid_citations: Cited ids that were not among the sources.
        citations: Distinct valid record ids cited in the final answer.
        supported_claims: Claims (cited sentences) judged supported.
        total_claims: Claims checked.
    """

    answer: str
    kept: int = 0
    dropped: list[dict[str, str]] = field(default_factory=list)
    repaired: list[str] = field(default_factory=list)
    invalid_citations: list[int] = field(default_factory=list)
    citations: list[int] = field(default_factory=list)
    supported_claims: int = 0
    total_claims: int = 0

    @property
    def ok(self) -> bool:
        """True if at least one cited, supported sentence survived."""
        return bool(self.citations)

    @property
    def citation_precision(self) -> float | None:
        """Supported claims / checked claims (``None`` when nothing was checked)."""
        return self.supported_claims / self.total_claims if self.total_claims else None


def verify_answer(
    answer: str,
    sources: Mapping[int, Mapping[str, Any]],
    judge: Mapping[int, bool] | None = None,
) -> Verification:
    """Verify an answer against its sources (see module docstring).

    Args:
        answer: Generated answer with ``[#id]`` citations.
        sources: Record id -> serialized hit given to the generator.
        judge: Optional LLM verdicts, indexed by sentence position in :func:`split_claims`.

    Returns:
        The :class:`Verification`.
    """
    texts = {rid: source_text(h) for rid, h in sources.items()}
    result = Verification(answer="")
    kept: list[str] = []
    for i, sentence in enumerate(split_claims(answer)):
        cited = extract_citations(sentence)
        invalid = [c for c in cited if c not in sources]
        result.invalid_citations += [c for c in invalid if c not in result.invalid_citations]
        valid = [c for c in cited if c in sources]
        if invalid:
            sentence = CITATION.sub(
                lambda m, bad=invalid: "" if int(m.group(1)) in bad else m.group(0), sentence
            ).rstrip()
        if not valid:
            if not _is_claim(sentence):
                kept.append(sentence)
                continue
            best = max(texts, key=lambda r: support_score(sentence, texts[r]), default=None)
            if best is not None and support_score(sentence, texts[best]) >= REPAIR_THRESHOLD:
                sentence = f"{sentence.rstrip()} [#{best}]"
                result.repaired.append(sentence)
                valid = [best]
            else:
                result.dropped.append({"sentence": sentence, "reason": "uncited claim"})
                continue
        result.total_claims += 1
        lexical = max(support_score(sentence, texts[c]) for c in valid)
        supported = lexical >= SUPPORT_THRESHOLD or bool(judge and judge.get(i))
        if not supported:
            result.dropped.append(
                {"sentence": sentence, "reason": f"not supported by cited source ({lexical:.2f})"}
            )
            continue
        result.supported_claims += 1
        kept.append(sentence)
        for c in valid:
            if c not in result.citations:
                result.citations.append(c)
    result.kept = len(kept)
    result.answer = _join(kept)
    return result


def _join(sentences: list[str]) -> str:
    out = ""
    for s in sentences:
        if not out:
            out = s
        elif s.startswith(("-", "*", "1", "2", "3", "4", "5")) or out.endswith(":"):
            out += "\n" + s
        else:
            out += " " + s
    return out.strip()
