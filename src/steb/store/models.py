"""Data model shared by capture, ingestion, storage, retrieval and the agent.

* :class:`CaptureContext` - where and when an error happened (one per occurrence).
* :class:`RecordDraft` - a processed, redacted error ready to be stored (output of the ingestion
  pipeline; input of :meth:`steb.store.sqlite.Store.upsert_error`).
* :class:`ErrorRecord` - a stored record (one per distinct error per project and source).
* :class:`Occurrence` - one hit of a record, with its context.
* :class:`Fix` - a fix linked to a record (commit + diff, note, URL).

External knowledge-base documents (Stack Overflow, GitHub issues) use the same record type with
``source`` set accordingly and the answer stored in ``solution``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

__all__ = [
    "Source",
    "Status",
    "CaptureContext",
    "RecordDraft",
    "ErrorRecord",
    "Occurrence",
    "Fix",
]


class Source(StrEnum):
    """Where a record comes from."""

    CAPTURED = "captured"
    STACKOVERFLOW = "stackoverflow"
    GITHUB = "github"
    MANUAL = "manual"


class Status(StrEnum):
    """Resolution status of a record."""

    UNRESOLVED = "unresolved"
    RESOLVED = "resolved"


@dataclass
class CaptureContext:
    """Context of one error occurrence.

    Attributes:
        command: The command line that failed (redacted).
        cwd: Working directory (redacted).
        project: Project name (git repository name, else directory name).
        git_root: Repository root, if inside a git repository.
        git_branch: Current branch, if known.
        git_commit: Current commit sha, if known.
        git_dirty: Whether the working tree had uncommitted changes.
        os: Operating system description.
        python_version: Python version of the interpreter that ran steb.
        language: Language guess from the command (refined by the parser).
        exit_code: Exit code of the failed command.
        timestamp: ISO-8601 UTC timestamp.
        packages: Versions of packages involved in the error (``{"pandas": "2.2.3"}``).
    """

    command: str = ""
    cwd: str = ""
    project: str = ""
    git_root: str | None = None
    git_branch: str | None = None
    git_commit: str | None = None
    git_dirty: bool | None = None
    os: str = ""
    python_version: str = ""
    language: str = "unknown"
    exit_code: int | None = None
    timestamp: str = ""
    packages: dict[str, str] = field(default_factory=dict)


@dataclass
class RecordDraft:
    """A processed error, ready to be inserted or merged into the store.

    Attributes:
        source: Where the error comes from.
        project: Project the error belongs to (empty for external sources).
        fingerprint: Stable grouping key (see :mod:`steb.ingest.fingerprint`).
        exception_type: Exception class name.
        message: Redacted exception message.
        message_template: Message with values replaced, used in the fingerprint.
        raw_text: Full redacted error text.
        normalized_text: Normalized text used for retrieval.
        language: ``python``, ``javascript`` or ``unknown``.
        library: Main third-party library involved (innermost library frame), if any.
        packages: Versions of the packages involved.
        content_hash: Hash of the normalized text (change detection).
        title: Title for external documents (question / issue title).
        url: Canonical URL for external documents.
        solution: Accepted answer / fix description for external documents.
        external_id: Identifier in the external source (question id, ``owner/repo#123``).
        tags: Free-form tags (e.g. Stack Overflow tags).
        context: Occurrence context for captured errors.
        redactions: Number of redactions applied while processing.
    """

    source: Source
    project: str
    fingerprint: str
    exception_type: str
    message: str
    message_template: str
    raw_text: str
    normalized_text: str
    language: str
    library: str | None = None
    packages: dict[str, str] = field(default_factory=dict)
    content_hash: str = ""
    title: str | None = None
    url: str | None = None
    solution: str | None = None
    external_id: str | None = None
    tags: list[str] = field(default_factory=list)
    context: CaptureContext | None = None
    redactions: int = 0


@dataclass
class Fix:
    """A fix linked to a record.

    Attributes:
        id: Fix id.
        record_id: The record it fixes.
        commit_sha: Commit that fixed the error, if any.
        diff: Redacted diff of that commit (possibly truncated).
        note: Free-text note.
        url: Link to a source (issue, answer, docs).
        created_at: ISO-8601 UTC timestamp.
    """

    id: int
    record_id: int
    commit_sha: str | None
    diff: str | None
    note: str | None
    url: str | None
    created_at: str


@dataclass
class Occurrence:
    """One occurrence of a record.

    Attributes:
        id: Occurrence id.
        record_id: The record that occurred.
        timestamp: When it happened (ISO-8601 UTC).
        command: Command that failed.
        cwd: Working directory.
        git_branch: Branch at the time.
        git_commit: Commit at the time.
        exit_code: Exit code of the command.
    """

    id: int
    record_id: int
    timestamp: str
    command: str | None
    cwd: str | None
    git_branch: str | None
    git_commit: str | None
    exit_code: int | None


@dataclass
class ErrorRecord:
    """A stored error record.

    Attributes mirror :class:`RecordDraft`, plus storage bookkeeping: ``id``, ``status``,
    ``occurrence_count``, ``first_seen`` / ``last_seen`` and ``created_at`` / ``updated_at``.
    ``os`` and ``python_version`` come from the first occurrence. ``fixes`` and ``occurrences``
    are only filled by :meth:`steb.store.sqlite.Store.get`.
    """

    id: int
    source: Source
    project: str
    fingerprint: str
    exception_type: str
    message: str
    message_template: str
    raw_text: str
    normalized_text: str
    language: str
    library: str | None
    packages: dict[str, str]
    os: str | None
    python_version: str | None
    status: Status
    occurrence_count: int
    first_seen: str
    last_seen: str
    content_hash: str
    title: str | None
    url: str | None
    solution: str | None
    external_id: str | None
    tags: list[str]
    created_at: str
    updated_at: str
    fixes: list[Fix] = field(default_factory=list)
    occurrences: list[Occurrence] = field(default_factory=list)

    @property
    def headline(self) -> str:
        """``ExceptionType: first message line`` (or the title for external documents)."""
        first = self.message.strip().splitlines()[0] if self.message.strip() else ""
        head = f"{self.exception_type}: {first}" if self.exception_type and first else first
        return head or self.title or self.exception_type

    @property
    def citation(self) -> str:
        """Short citation label used in answers, e.g. ``record #12`` or the external URL."""
        return f"record #{self.id}"
