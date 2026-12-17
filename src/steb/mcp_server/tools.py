"""The steb tool surface: plain Python functions returning JSON-serializable dictionaries.

The MCP server (:mod:`steb.mcp_server.server`) exposes exactly these functions as MCP tools, and
the LangGraph agent calls the same functions either in-process or through MCP. Keeping one
implementation guarantees that a coding agent and the steb agent see identical results.

Every hit carries a ``citation`` (``record #12``) and, when available, the commit sha and URL,
so callers can cite their sources.
"""

from __future__ import annotations

import shlex
from typing import Any

from steb.capture.context import collect_context
from steb.capture.service import link_fix_from_git, record_error_text
from steb.config import Settings, get_settings
from steb.retrieval.hybrid import Hit, Retriever, SearchFilters, build_retriever
from steb.store.models import CaptureContext, ErrorRecord, Fix, Source, Status
from steb.store.sqlite import Store

__all__ = ["StebTools", "record_to_dict", "hit_to_dict", "KB_SOURCES"]

KB_SOURCES = [str(Source.STACKOVERFLOW), str(Source.GITHUB), str(Source.MANUAL)]
_DIFF_EXCERPT = 1200
_TEXT_EXCERPT = 1500


def _fix_to_dict(f: Fix, with_diff: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "fix_id": f.id,
        "date": f.created_at[:10],
        "commit": f.commit_sha,
        "note": f.note,
        "url": f.url,
    }
    if with_diff and f.diff:
        out["diff"] = f.diff if len(f.diff) <= _DIFF_EXCERPT else f.diff[:_DIFF_EXCERPT] + "\n..."
    return out


def record_to_dict(rec: ErrorRecord, *, with_diff: bool = False) -> dict[str, Any]:
    """Serialize a record for tools.

    Args:
        rec: The record (with fixes / occurrences loaded when available).
        with_diff: Include (truncated) fix diffs.

    Returns:
        A JSON-serializable dictionary.
    """
    last = rec.occurrences[-1] if rec.occurrences else None
    return {
        "record_id": rec.id,
        "citation": rec.citation,
        "source": str(rec.source),
        "url": rec.url,
        "title": rec.title,
        "headline": rec.headline,
        "exception_type": rec.exception_type,
        "project": rec.project or None,
        "language": rec.language,
        "library": rec.library,
        "packages": rec.packages,
        "status": str(rec.status),
        "occurrence_count": rec.occurrence_count,
        "first_seen": rec.first_seen,
        "last_seen": rec.last_seen,
        "last_command": last.command if last else None,
        "last_branch": last.git_branch if last else None,
        "last_commit": last.git_commit if last else None,
        "fixes": [_fix_to_dict(f, with_diff) for f in rec.fixes],
        "solution": rec.solution[:_TEXT_EXCERPT] if rec.solution else None,
        "error": rec.raw_text.strip()[-_TEXT_EXCERPT:],
    }


def hit_to_dict(hit: Hit) -> dict[str, Any]:
    """Serialize a retrieval hit (record + scores + version check).

    Args:
        hit: The hit.

    Returns:
        A JSON-serializable dictionary.
    """
    d = record_to_dict(hit.record, with_diff=True)
    d.update(
        {
            "confidence": round(hit.confidence, 4),
            "exact_match": hit.exact,
            "retrievers": hit.ranks,
            "version_check": hit.version.status,
            "version_notes": hit.version.details,
        }
    )
    return d


class StebTools:
    """Shared state (store + retriever) behind the tool functions.

    Args:
        store: An open store (default: the configured database, opened lazily).
        retriever: A retriever (default: built from settings lazily).
        settings: Settings.
    """

    def __init__(
        self,
        store: Store | None = None,
        retriever: Retriever | None = None,
        settings: Settings | None = None,
    ) -> None:
        """Create the tool context."""
        self.settings = settings or get_settings()
        self._store = store
        self._retriever = retriever

    @property
    def store(self) -> Store:
        """The store (opened on first use)."""
        if self._store is None:
            self._store = Store(self.settings.db_path)
        return self._store

    @property
    def retriever(self) -> Retriever:
        """The retriever (built on first use)."""
        if self._retriever is None:
            self._retriever = build_retriever(self.store, self.settings)
        return self._retriever

    # ------------------------------------------------------------------ search

    def search_past_errors(
        self,
        error_text: str,
        k: int = 5,
        project: str | None = None,
        language: str | None = None,
        library: str | None = None,
        status: str | None = None,
        packages: dict[str, str] | None = None,
        mode: str = "hybrid",
    ) -> dict[str, Any]:
        """Search the personal error memory.

        Args:
            error_text: The error (traceback or message).
            k: Number of results.
            project: Only this project.
            language: Only this language.
            library: Only this library.
            status: ``resolved`` or ``unresolved``.
            packages: Your package versions, for version-aware ranking.
            mode: Retrieval mode (``exact``, ``bm25``, ``dense``, ``hybrid``, ``hybrid_rerank``).

        Returns:
            ``{"query": ..., "results": [hit, ...]}``.
        """
        filters = SearchFilters(
            language=language,
            library=library,
            project=project,
            source=str(Source.CAPTURED),
            status=status,
        )
        hits = self.retriever.search(
            error_text,
            k=k,
            mode=mode,
            filters=filters,
            packages=packages,  # type: ignore[arg-type]
        )
        return {"query": error_text[:500], "results": [hit_to_dict(h) for h in hits]}

    def search_knowledge_base(
        self,
        error_text: str,
        k: int = 5,
        language: str | None = None,
        library: str | None = None,
        packages: dict[str, str] | None = None,
        mode: str = "hybrid",
    ) -> dict[str, Any]:
        """Search the external knowledge base (Stack Overflow, GitHub issues, manual notes).

        Args:
            error_text: The error.
            k: Number of results.
            language: Only this language.
            library: Only this library.
            packages: Your package versions.
            mode: Retrieval mode.

        Returns:
            ``{"query": ..., "results": [hit, ...]}``.
        """
        filters = SearchFilters(language=language, library=library, source=KB_SOURCES)
        hits = self.retriever.search(
            error_text,
            k=k,
            mode=mode,
            filters=filters,
            packages=packages,  # type: ignore[arg-type]
        )
        return {"query": error_text[:500], "results": [hit_to_dict(h) for h in hits]}

    # ------------------------------------------------------------------ records

    def get_fix(self, record_id: int) -> dict[str, Any]:
        """Return a record with its fixes (including diffs), occurrences and context.

        Args:
            record_id: The record id.

        Returns:
            The record, or ``{"error": ...}`` if it does not exist.
        """
        rec = self.store.get(record_id)
        if rec is None:
            return {"error": f"no record #{record_id}"}
        out = record_to_dict(rec, with_diff=True)
        out["occurrences"] = [
            {
                "date": o.timestamp,
                "command": o.command,
                "branch": o.git_branch,
                "commit": o.git_commit,
                "exit_code": o.exit_code,
            }
            for o in rec.occurrences[-10:]
        ]
        return out

    def record_error(
        self,
        error_text: str,
        command: str | None = None,
        cwd: str | None = None,
        project: str | None = None,
        exit_code: int | None = None,
    ) -> dict[str, Any]:
        """Record an error (deduplicated: a repeat increments the occurrence count).

        Args:
            error_text: The error output.
            command: The command that failed.
            cwd: Working directory (git branch / commit are collected from it).
            project: Project name (default: repository or directory name of ``cwd``).
            exit_code: Exit code of the command.

        Returns:
            ``{"record_id", "created", "occurrence_count", "status", "fixes", ...}``.
        """
        cmd = shlex.split(command, posix=True) if command else []
        if cwd:
            ctx = collect_context(cmd or ["unknown"], cwd)
            if not command:
                ctx.command = ""
        else:
            ctx = CaptureContext(command=command or "", project=project or "")
        if project:
            ctx.project = project
        ctx.exit_code = exit_code
        result, rec = record_error_text(self.store, error_text, ctx)
        out = record_to_dict(rec)
        out.update({"created": result.created, "seen_before": not result.created})
        return out

    def link_fix(
        self,
        record_id: int,
        commit: str | None = None,
        note: str | None = None,
        url: str | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        """Attach a fix to a record and mark it resolved.

        Args:
            record_id: The record to resolve.
            commit: Commit that fixed it (resolved in ``cwd``; its diff is stored, redacted).
            note: What fixed it.
            url: Link to a source.
            cwd: Directory inside the git repository.

        Returns:
            The fix, or ``{"error": ...}``.
        """
        try:
            fix = link_fix_from_git(
                self.store,
                record_id,
                commit=commit,
                note=note,
                url=url,
                cwd=cwd,
                settings=self.settings,
            )
        except KeyError:
            return {"error": f"no record #{record_id}"}
        except ValueError as exc:
            return {"error": str(exc)}
        return {"record_id": record_id, "status": str(Status.RESOLVED), **_fix_to_dict(fix, False)}

    def list_recent_errors(
        self, limit: int = 10, status: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        """List recently seen errors.

        Args:
            limit: Maximum number of records.
            status: ``resolved`` or ``unresolved``.
            project: Only this project.

        Returns:
            ``{"results": [record, ...]}`` (without error text).
        """
        recs = self.store.list_records(limit=limit, status=status, project=project)
        results = []
        for r in recs:
            d = record_to_dict(r)
            d.pop("error", None)
            results.append(d)
        return {"results": results}
