"""Prompts and source formatting for the agent."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "SYSTEM_PROMPT",
    "ABSTAIN_TOKEN",
    "format_sources",
    "answer_prompt",
    "rewrite_prompt",
    "judge_prompt",
]

ABSTAIN_TOKEN = "ABSTAIN"

SYSTEM_PROMPT = f"""You are steb ("seen this error before"), a developer's personal error memory.
You answer ONLY from the numbered sources you are given: the developer's own past errors and
fixes, and external knowledge-base entries (Stack Overflow, GitHub issues).

Rules:
- Every sentence that states a fact or a fix must end with a citation like [#12] naming the
  source(s) it comes from. Never cite an id that is not in the sources.
- Prefer the developer's own past fixes. Say when and where they hit the error and how they
  fixed it (date, project, commit, note).
- If a source's version check says "mismatch", warn that the fix was recorded with a different
  package version and may not apply.
- Do not invent commands, versions, dates or commits that are not in the sources.
- If none of the sources is about this error, reply with exactly {ABSTAIN_TOKEN}.
- Be brief: at most 6 sentences, no preamble."""


def _fix_lines(hit: Mapping[str, Any]) -> list[str]:
    lines = []
    for f in hit.get("fixes") or []:
        bits = [f"fixed on {f.get('date')}"]
        if f.get("commit"):
            bits.append(f"commit {str(f['commit'])[:10]}")
        if f.get("note"):
            bits.append(f"note: {f['note']}")
        if f.get("url"):
            bits.append(f"link: {f['url']}")
        lines.append("  Fix: " + "; ".join(bits))
        if f.get("diff"):
            lines.append("  Diff excerpt:\n" + _indent(str(f["diff"])[:800], 4))
    return lines


def _indent(text: str, n: int) -> str:
    pad = " " * n
    return "\n".join(pad + line for line in text.splitlines())


def format_sources(hits: Sequence[Mapping[str, Any]]) -> str:
    """Render retrieved hits as the numbered source block of the prompt.

    Args:
        hits: Serialized hits.

    Returns:
        The source block.
    """
    blocks = []
    for h in hits:
        rid = h["record_id"]
        if h.get("source") == "captured":
            head = (
                f"[#{rid}] personal memory - project {h.get('project') or '?'}, "
                f"seen {h.get('occurrence_count')}x, first {str(h.get('first_seen'))[:10]}, "
                f"last {str(h.get('last_seen'))[:10]}, status {h.get('status')}"
            )
        else:
            head = f"[#{rid}] {h.get('source')} - {h.get('title') or ''} {h.get('url') or ''}"
        lines = [head.strip()]
        if h.get("exact_match"):
            lines.append("  Exact fingerprint match with the current error.")
        if h.get("packages"):
            pk = ", ".join(f"{k}=={v}" for k, v in h["packages"].items())
            lines.append(f"  Recorded with: {pk}")
        if h.get("version_check") and h["version_check"] != "unknown":
            notes = "; ".join(h.get("version_notes") or [])
            lines.append(f"  Version check: {h['version_check']} ({notes})")
        lines.append(
            "  Error:\n" + _indent(str(h.get("error") or h.get("headline") or "")[-900:], 4)
        )
        if h.get("solution"):
            lines.append("  Solution:\n" + _indent(str(h["solution"])[:900], 4))
        lines += _fix_lines(h)
        if h.get("source") == "captured" and not h.get("fixes"):
            lines.append("  No fix was recorded for this error.")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def answer_prompt(error_text: str, hits: Sequence[Mapping[str, Any]]) -> str:
    """The user message asking for a cited answer.

    Args:
        error_text: The current error.
        hits: Sources.

    Returns:
        The prompt.
    """
    return (
        f"Current error:\n{error_text.strip()[-2500:]}\n\nSources:\n{format_sources(hits)}\n\n"
        "Answer: what is this error and how did the developer (or the knowledge base) fix it? "
        "Cite every sentence."
    )


def rewrite_prompt(error_text: str, previous_query: str) -> str:
    """Ask for a better search query when retrieval was weak.

    Args:
        error_text: The current error.
        previous_query: The query that did not retrieve anything relevant.

    Returns:
        The prompt.
    """
    return (
        "A search over past errors found nothing relevant for this error. Write ONE short search "
        "query (max 20 words) that names the exception type, the key message and the library "
        "involved, without file paths, line numbers or values. Reply with the query only.\n\n"
        f"Error:\n{error_text.strip()[-2000:]}\n\nPrevious query:\n{previous_query[-500:]}"
    )


def judge_prompt(claims: Sequence[tuple[int, str, str]]) -> str:
    """Ask an LLM whether each claim is supported by its cited source text.

    Args:
        claims: ``(index, claim, source_text)`` triples.

    Returns:
        The prompt (expects a JSON object ``{"<index>": true|false, ...}`` as the reply).
    """
    parts = [
        "For each numbered claim, decide if the SOURCE fully supports it. Reply with only a JSON "
        'object mapping the claim number to true or false, e.g. {"0": true, "3": false}.'
    ]
    for i, claim, src in claims:
        parts.append(f"\nClaim {i}: {claim}\nSOURCE {i}:\n{src[:1500]}")
    return "\n".join(parts)
