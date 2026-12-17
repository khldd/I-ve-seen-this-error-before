"""High-level capture operations shared by the CLI and the MCP server.

* :func:`capture_command` - run a command and record its failure (``steb run``).
* :func:`record_error_text` - record an error from text plus optional context (MCP
  ``record_error``, piped input).
* :func:`link_fix_from_git` - attach a fix with the redacted diff of a commit (``steb fix``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from steb.capture.context import (
    collect_context,
    git_diff_for_commit,
    package_versions,
    resolve_commit,
)
from steb.capture.runner import run_and_capture
from steb.config import Settings, get_settings
from steb.ingest.parse import parse_error
from steb.ingest.pipeline import local_identity_literals, process
from steb.ingest.redact import redact
from steb.store.models import CaptureContext, ErrorRecord, Fix, Source
from steb.store.sqlite import Store, UpsertResult, now_iso

__all__ = [
    "CaptureOutcome",
    "capture_command",
    "record_error_text",
    "link_fix_from_git",
    "open_store",
]


def open_store(settings: Settings | None = None) -> Store:
    """Open the store configured in the settings.

    Args:
        settings: Settings to use (defaults to :func:`steb.config.get_settings`).

    Returns:
        An open :class:`Store`.
    """
    settings = settings or get_settings()
    return Store(settings.db_path)


@dataclass(frozen=True)
class CaptureOutcome:
    """Result of :func:`capture_command`.

    Attributes:
        exit_code: Exit code of the command.
        upsert: Store result when the command failed with some stderr, else ``None``.
        record: The stored record (with fixes) when one was written, else ``None``.
        pending: For successful runs: an unresolved record previously produced by the same
            command in the same project (a candidate to link the current change to).
        truncated: True if stderr was truncated before capture.
    """

    exit_code: int
    upsert: UpsertResult | None = None
    record: ErrorRecord | None = None
    pending: ErrorRecord | None = None
    truncated: bool = False


def record_error_text(
    store: Store,
    text: str,
    context: CaptureContext | None = None,
    *,
    source: Source = Source.CAPTURED,
) -> tuple[UpsertResult, ErrorRecord]:
    """Process error text and store it (insert or merge).

    Args:
        store: The store.
        text: Raw (unredacted) error text.
        context: Occurrence context; package versions are filled from the raw text's library
            frames when missing.
        source: Record source.

    Returns:
        The upsert result and the stored record with its fixes.
    """
    if context is not None:
        if not context.timestamp:
            context.timestamp = now_iso()
        if not context.packages:
            # Version lookup needs the real (unredacted) paths; only versions are kept.
            context.packages = package_versions(parse_error(text))
    literals = local_identity_literals()
    if context is not None:
        context.command = redact(context.command, literals).text
        context.cwd = redact(context.cwd, literals).text
        if context.git_root:
            context.git_root = redact(context.git_root, literals).text
    draft, _ = process(text, context, source=source, extra_literals=literals)
    result = store.upsert_error(draft)
    record = store.get(result.record_id)
    assert record is not None
    return result, record


def capture_command(
    cmd: Sequence[str],
    store: Store,
    *,
    settings: Settings | None = None,
    cwd: str | None = None,
    echo: bool = True,
) -> CaptureOutcome:
    """Run a command; on failure record its stderr with full context.

    Args:
        cmd: The command as an argument list.
        store: The store to write to.
        settings: Settings (stderr cap).
        cwd: Working directory for the command.
        echo: Stream the command's stderr to the terminal.

    Returns:
        The :class:`CaptureOutcome`.
    """
    settings = settings or get_settings()
    context = collect_context(cmd, cwd)
    started = now_iso()
    result = run_and_capture(cmd, cwd=cwd, max_bytes=settings.max_stderr_bytes, echo=echo)
    if result.exit_code == 0:
        literals = local_identity_literals()
        pending = store.find_unresolved_for(context.project, redact(context.command, literals).text)
        return CaptureOutcome(0, pending=pending)
    if not result.stderr.strip():
        return CaptureOutcome(result.exit_code, truncated=result.truncated)
    context.exit_code = result.exit_code
    context.timestamp = started
    upsert, record = record_error_text(store, result.stderr, context)
    return CaptureOutcome(result.exit_code, upsert, record, truncated=result.truncated)


def link_fix_from_git(
    store: Store,
    record_id: int,
    *,
    commit: str | None = None,
    note: str | None = None,
    url: str | None = None,
    cwd: str | Path | None = None,
    settings: Settings | None = None,
) -> Fix:
    """Link a fix to a record, resolving ``commit`` and storing its redacted diff.

    Args:
        store: The store.
        record_id: Record to resolve.
        commit: A commit-ish (``HEAD``, sha, branch); resolved in ``cwd``.
        note: Free-text note.
        url: Source URL.
        cwd: Directory inside the git repository (defaults to the current directory).
        settings: Settings (diff size cap).

    Returns:
        The stored fix.

    Raises:
        ValueError: If ``commit`` can't be resolved, or nothing is given.
        KeyError: If the record does not exist.
    """
    settings = settings or get_settings()
    literals = local_identity_literals()
    sha: str | None = None
    diff: str | None = None
    if commit:
        where = Path(cwd or ".")
        sha = resolve_commit(commit, where)
        if sha is None:
            # Not resolvable here: keep the user's reference verbatim if it looks like a sha.
            if all(c in "0123456789abcdef" for c in commit.lower()) and len(commit) >= 7:
                sha = commit.lower()
            else:
                raise ValueError(f"cannot resolve commit {commit!r} in {where.resolve()}")
        else:
            raw = git_diff_for_commit(sha, where, settings.max_diff_bytes)
            diff = redact(raw, literals).text if raw else None
    if note:
        note = redact(note, literals).text
    return store.link_fix(record_id, commit_sha=sha, diff=diff, note=note, url=url)
