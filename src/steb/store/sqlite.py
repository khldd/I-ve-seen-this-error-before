"""SQLite store: the source of truth for records, occurrences and fixes.

Design notes:

* **Deduplication.** A record is unique per ``(source, project, dedup_key)``. For captured
  errors the dedup key is the fingerprint, so a repeated error increments ``occurrence_count``
  and appends an occurrence instead of creating a duplicate. External documents use their
  external id (or content hash), because two different Stack Overflow questions can share a
  fingerprint and must stay separate documents.
* **Updates.** ``updated_at`` changes whenever *indexed* content changes (new record, changed
  external document, fix linked or removed). Search indexes use it to re-index incrementally.
  Merely seeing an error again only touches ``last_seen`` / ``occurrence_count``.
* **Search indexes.** The BM25 index is an FTS5 table over the records table, kept consistent by
  triggers inside the same transaction as every insert / update / delete. Embeddings live in
  the ``embeddings`` table (one row per record, model and text mode) and are deleted by
  ``ON DELETE CASCADE``; :mod:`steb.retrieval.dense` re-embeds rows whose ``updated_at`` changed.
* **Schema versioning** uses ``PRAGMA user_version`` with an ordered list of migrations.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from steb.store.models import (
    CaptureContext,
    ErrorRecord,
    Fix,
    Occurrence,
    RecordDraft,
    Source,
    Status,
)

__all__ = ["Store", "UpsertResult", "now_iso"]


def now_iso(precise: bool = False) -> str:
    """Return the current UTC time as an ISO-8601 string.

    Args:
        precise: Use microsecond precision. ``updated_at`` uses it so that two changes within
            the same second still look different to the index sync.

    Returns:
        The timestamp.
    """
    return datetime.now(UTC).isoformat(timespec="microseconds" if precise else "seconds")


_MIGRATIONS: list[str] = [
    # v1: records, occurrences, fixes
    """
    CREATE TABLE records (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        source           TEXT NOT NULL,
        project          TEXT NOT NULL DEFAULT '',
        dedup_key        TEXT NOT NULL,
        fingerprint      TEXT NOT NULL,
        exception_type   TEXT NOT NULL DEFAULT '',
        message          TEXT NOT NULL DEFAULT '',
        message_template TEXT NOT NULL DEFAULT '',
        raw_text         TEXT NOT NULL DEFAULT '',
        normalized_text  TEXT NOT NULL DEFAULT '',
        language         TEXT NOT NULL DEFAULT 'unknown',
        library          TEXT,
        packages         TEXT NOT NULL DEFAULT '{}',
        os               TEXT,
        python_version   TEXT,
        status           TEXT NOT NULL DEFAULT 'unresolved',
        occurrence_count INTEGER NOT NULL DEFAULT 1,
        first_seen       TEXT NOT NULL,
        last_seen        TEXT NOT NULL,
        content_hash     TEXT NOT NULL DEFAULT '',
        title            TEXT,
        url              TEXT,
        solution         TEXT,
        external_id      TEXT,
        tags             TEXT NOT NULL DEFAULT '[]',
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        UNIQUE (source, project, dedup_key)
    );
    CREATE INDEX idx_records_fingerprint ON records (fingerprint);
    CREATE INDEX idx_records_status ON records (status);
    CREATE INDEX idx_records_updated ON records (updated_at);

    CREATE TABLE occurrences (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        record_id   INTEGER NOT NULL REFERENCES records (id) ON DELETE CASCADE,
        timestamp   TEXT NOT NULL,
        command     TEXT,
        cwd         TEXT,
        git_branch  TEXT,
        git_commit  TEXT,
        exit_code   INTEGER
    );
    CREATE INDEX idx_occurrences_record ON occurrences (record_id);

    CREATE TABLE fixes (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        record_id   INTEGER NOT NULL REFERENCES records (id) ON DELETE CASCADE,
        commit_sha  TEXT,
        diff        TEXT,
        note        TEXT,
        url         TEXT,
        created_at  TEXT NOT NULL
    );
    CREATE INDEX idx_fixes_record ON fixes (record_id);
    """,
    # v2: BM25 full-text index (FTS5, kept in sync by triggers) and the embedding store
    """
    CREATE VIRTUAL TABLE records_fts USING fts5(
        exception_type, title, library, solution, normalized_text, raw_text,
        content='records', content_rowid='id', tokenize="unicode61 tokenchars '_'"
    );
    CREATE TRIGGER records_fts_ai AFTER INSERT ON records BEGIN
        INSERT INTO records_fts (rowid, exception_type, title, library, solution,
                                 normalized_text, raw_text)
        VALUES (new.id, new.exception_type, new.title, new.library, new.solution,
                new.normalized_text, new.raw_text);
    END;
    CREATE TRIGGER records_fts_ad AFTER DELETE ON records BEGIN
        INSERT INTO records_fts (records_fts, rowid, exception_type, title, library, solution,
                                 normalized_text, raw_text)
        VALUES ('delete', old.id, old.exception_type, old.title, old.library, old.solution,
                old.normalized_text, old.raw_text);
    END;
    CREATE TRIGGER records_fts_au AFTER UPDATE OF exception_type, title, library, solution,
            normalized_text, raw_text ON records BEGIN
        INSERT INTO records_fts (records_fts, rowid, exception_type, title, library, solution,
                                 normalized_text, raw_text)
        VALUES ('delete', old.id, old.exception_type, old.title, old.library, old.solution,
                old.normalized_text, old.raw_text);
        INSERT INTO records_fts (rowid, exception_type, title, library, solution,
                                 normalized_text, raw_text)
        VALUES (new.id, new.exception_type, new.title, new.library, new.solution,
                new.normalized_text, new.raw_text);
    END;
    INSERT INTO records_fts (records_fts) VALUES ('rebuild');

    CREATE TABLE embeddings (
        record_id   INTEGER NOT NULL REFERENCES records (id) ON DELETE CASCADE,
        model       TEXT NOT NULL,
        text_mode   TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        dim         INTEGER NOT NULL,
        vector      BLOB NOT NULL,
        PRIMARY KEY (record_id, model, text_mode)
    );
    """,
]

SCHEMA_VERSION = len(_MIGRATIONS)
"""Current schema version (``PRAGMA user_version`` after migrating)."""

# Record columns that callers may filter on with :meth:`Store.list_records`.
_FILTER_COLUMNS = ("source", "project", "status", "language", "library", "fingerprint")


@dataclass(frozen=True)
class UpsertResult:
    """Outcome of :meth:`Store.upsert_error`.

    Attributes:
        record_id: Id of the inserted or merged record.
        created: True if a new record was inserted.
        content_changed: True if indexed content changed (new record or updated document).
        occurrence_count: Occurrence count after the operation.
    """

    record_id: int
    created: bool
    content_changed: bool
    occurrence_count: int


def _dedup_key(draft: RecordDraft) -> str:
    if draft.source == Source.CAPTURED:
        return draft.fingerprint
    return draft.external_id or draft.content_hash or draft.fingerprint


class Store:
    """Access to the steb SQLite database.

    Args:
        path: Database file path, or ``":memory:"``. Parent directories are created.

    Example:
        >>> store = Store(":memory:")
        >>> store.count()
        0
    """

    def __init__(self, path: str | Path) -> None:
        """Open (and migrate) the database at ``path``."""
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    # ------------------------------------------------------------------ lifecycle

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        for i in range(version, len(_MIGRATIONS)):
            with self.conn:
                self.conn.executescript(_MIGRATIONS[i])
                self.conn.execute(f"PRAGMA user_version = {i + 1}")

    @property
    def schema_version(self) -> int:
        """The schema version of the open database."""
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def close(self) -> None:
        """Close the connection."""
        self.conn.close()

    def __enter__(self) -> Store:
        """Use the store as a context manager."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Close the store when leaving the ``with`` block."""
        self.close()

    # ------------------------------------------------------------------ writes

    def upsert_error(self, draft: RecordDraft) -> UpsertResult:
        """Insert a new record or merge the draft into the existing one.

        Captured errors with a known fingerprint get their ``occurrence_count`` incremented and
        an occurrence appended. External documents whose content hash changed are updated in
        place (the incremental-update path of the ingestion pipeline).

        Args:
            draft: Output of :func:`steb.ingest.pipeline.process`.

        Returns:
            What happened, see :class:`UpsertResult`.
        """
        ts = (draft.context.timestamp if draft.context and draft.context.timestamp else None) or (
            now_iso()
        )
        key = _dedup_key(draft)
        with self.conn:
            row = self.conn.execute(
                "SELECT id, occurrence_count, content_hash FROM records "
                "WHERE source = ? AND project = ? AND dedup_key = ?",
                (str(draft.source), draft.project, key),
            ).fetchone()
            if row is None:
                record_id = self._insert(draft, key, ts)
                self._add_occurrence(record_id, draft.context, ts)
                return UpsertResult(record_id, True, True, 1)

            record_id = int(row["id"])
            count = int(row["occurrence_count"])
            changed = draft.source != Source.CAPTURED and row["content_hash"] != draft.content_hash
            if changed:
                self._update_content(record_id, draft)
            if draft.source == Source.CAPTURED:
                count += 1
                packages = self._merged_packages(record_id, draft.packages)
                self.conn.execute(
                    "UPDATE records SET occurrence_count = ?, last_seen = ?, packages = ? "
                    "WHERE id = ?",
                    (count, ts, json.dumps(packages, sort_keys=True), record_id),
                )
                self._add_occurrence(record_id, draft.context, ts)
            return UpsertResult(record_id, False, changed, count)

    def _insert(self, d: RecordDraft, key: str, ts: str) -> int:
        now = now_iso(precise=True)
        ctx = d.context
        cur = self.conn.execute(
            """
            INSERT INTO records (
                source, project, dedup_key, fingerprint, exception_type, message,
                message_template, raw_text, normalized_text, language, library, packages, os,
                python_version, status, occurrence_count, first_seen, last_seen, content_hash,
                title, url, solution, external_id, tags, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(d.source),
                d.project,
                key,
                d.fingerprint,
                d.exception_type,
                d.message,
                d.message_template,
                d.raw_text,
                d.normalized_text,
                d.language,
                d.library,
                json.dumps(d.packages, sort_keys=True),
                ctx.os if ctx else None,
                ctx.python_version if ctx else None,
                str(Status.RESOLVED if d.solution else Status.UNRESOLVED),
                ts,
                ts,
                d.content_hash,
                d.title,
                d.url,
                d.solution,
                d.external_id,
                json.dumps(d.tags),
                now,
                now,
            ),
        )
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def _update_content(self, record_id: int, d: RecordDraft) -> None:
        self.conn.execute(
            """
            UPDATE records SET fingerprint = ?, exception_type = ?, message = ?,
                message_template = ?, raw_text = ?, normalized_text = ?, language = ?,
                library = ?, content_hash = ?, title = ?, url = ?, solution = ?, tags = ?,
                status = CASE WHEN ? IS NOT NULL THEN 'resolved' ELSE status END,
                updated_at = ?
            WHERE id = ?
            """,
            (
                d.fingerprint,
                d.exception_type,
                d.message,
                d.message_template,
                d.raw_text,
                d.normalized_text,
                d.language,
                d.library,
                d.content_hash,
                d.title,
                d.url,
                d.solution,
                json.dumps(d.tags),
                d.solution,
                self._next_updated_at(record_id),
                record_id,
            ),
        )

    def _next_updated_at(self, record_id: int) -> str:
        """A precise timestamp strictly later than the record's current ``updated_at``.

        The system clock can return the same value for two quick writes (Windows clock
        resolution), which would hide a change from the index sync; this guarantees a change.
        """
        now = now_iso(precise=True)
        row = self.conn.execute("SELECT updated_at FROM records WHERE id = ?", (record_id,))
        old = row.fetchone()
        if old is not None and old[0] >= now:
            bumped = datetime.fromisoformat(old[0]) + timedelta(microseconds=1)
            return bumped.isoformat(timespec="microseconds")
        return now

    def _merged_packages(self, record_id: int, new: dict[str, str]) -> dict[str, str]:
        row = self.conn.execute("SELECT packages FROM records WHERE id = ?", (record_id,))
        old: dict[str, str] = json.loads(row.fetchone()[0] or "{}")
        old.update(new)
        return old

    def _add_occurrence(self, record_id: int, ctx: CaptureContext | None, ts: str) -> None:
        if ctx is None:
            return
        self.conn.execute(
            "INSERT INTO occurrences (record_id, timestamp, command, cwd, git_branch, git_commit,"
            " exit_code) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (record_id, ts, ctx.command, ctx.cwd, ctx.git_branch, ctx.git_commit, ctx.exit_code),
        )

    def link_fix(
        self,
        record_id: int,
        *,
        commit_sha: str | None = None,
        diff: str | None = None,
        note: str | None = None,
        url: str | None = None,
    ) -> Fix:
        """Attach a fix to a record and mark the record resolved.

        Args:
            record_id: The record to fix.
            commit_sha: Commit that fixed the error.
            diff: (Redacted) diff of the fix.
            note: Free-text explanation.
            url: Link to a source.

        Returns:
            The stored fix.

        Raises:
            KeyError: If the record does not exist.
            ValueError: If no fix information is given.
        """
        if not any((commit_sha, diff, note, url)):
            raise ValueError("a fix needs at least one of commit_sha, diff, note or url")
        now = now_iso(precise=True)
        with self.conn:
            if (
                self.conn.execute("SELECT 1 FROM records WHERE id = ?", (record_id,)).fetchone()
                is None
            ):
                raise KeyError(record_id)
            cur = self.conn.execute(
                "INSERT INTO fixes (record_id, commit_sha, diff, note, url, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (record_id, commit_sha, diff, note, url, now),
            )
            self.conn.execute(
                "UPDATE records SET status = 'resolved', updated_at = ? WHERE id = ?",
                (self._next_updated_at(record_id), record_id),
            )
        assert cur.lastrowid is not None
        return Fix(int(cur.lastrowid), record_id, commit_sha, diff, note, url, now)

    def remove_fix(self, fix_id: int) -> None:
        """Delete a fix; the record becomes unresolved again if it has no fix left.

        Args:
            fix_id: The fix to delete.

        Raises:
            KeyError: If the fix does not exist.
        """
        with self.conn:
            row = self.conn.execute(
                "SELECT record_id FROM fixes WHERE id = ?", (fix_id,)
            ).fetchone()
            if row is None:
                raise KeyError(fix_id)
            self.conn.execute("DELETE FROM fixes WHERE id = ?", (fix_id,))
            self.conn.execute(
                "UPDATE records SET updated_at = ?, status = CASE WHEN EXISTS "
                "(SELECT 1 FROM fixes WHERE record_id = records.id) OR solution IS NOT NULL "
                "THEN 'resolved' ELSE 'unresolved' END WHERE id = ?",
                (self._next_updated_at(row["record_id"]), row["record_id"]),
            )

    def delete(self, record_id: int) -> bool:
        """Delete a record with its occurrences and fixes.

        Args:
            record_id: The record to delete.

        Returns:
            True if a record was deleted.
        """
        with self.conn:
            cur = self.conn.execute("DELETE FROM records WHERE id = ?", (record_id,))
        return cur.rowcount > 0

    # ------------------------------------------------------------------ reads

    def get(self, record_id: int, *, details: bool = True) -> ErrorRecord | None:
        """Fetch one record.

        Args:
            record_id: The record id.
            details: Also load fixes and occurrences.

        Returns:
            The record, or ``None`` if it does not exist.
        """
        row = self.conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
        if row is None:
            return None
        rec = _row_to_record(row)
        if details:
            rec.fixes = self.fixes_for(record_id)
            rec.occurrences = self.occurrences_for(record_id)
        return rec

    def get_many(self, record_ids: list[int], *, details: bool = False) -> dict[int, ErrorRecord]:
        """Fetch several records at once.

        Args:
            record_ids: Record ids.
            details: Also load fixes and occurrences.

        Returns:
            Mapping from id to record (missing ids are left out).
        """
        if not record_ids:
            return {}
        marks = ",".join("?" * len(record_ids))
        rows = self.conn.execute(f"SELECT * FROM records WHERE id IN ({marks})", record_ids)
        out = {int(r["id"]): _row_to_record(r) for r in rows}
        if details:
            for rid, rec in out.items():
                rec.fixes = self.fixes_for(rid)
                rec.occurrences = self.occurrences_for(rid)
        return out

    def fixes_for(self, record_id: int) -> list[Fix]:
        """Return the fixes of a record, oldest first.

        Args:
            record_id: The record id.

        Returns:
            The fixes.
        """
        rows = self.conn.execute(
            "SELECT * FROM fixes WHERE record_id = ? ORDER BY id", (record_id,)
        ).fetchall()
        return [
            Fix(
                r["id"],
                r["record_id"],
                r["commit_sha"],
                r["diff"],
                r["note"],
                r["url"],
                r["created_at"],
            )
            for r in rows
        ]

    def occurrences_for(self, record_id: int) -> list[Occurrence]:
        """Return the occurrences of a record, oldest first.

        Args:
            record_id: The record id.

        Returns:
            The occurrences.
        """
        rows = self.conn.execute(
            "SELECT * FROM occurrences WHERE record_id = ? ORDER BY id", (record_id,)
        ).fetchall()
        return [
            Occurrence(
                r["id"],
                r["record_id"],
                r["timestamp"],
                r["command"],
                r["cwd"],
                r["git_branch"],
                r["git_commit"],
                r["exit_code"],
            )
            for r in rows
        ]

    def list_records(
        self, *, limit: int | None = 50, offset: int = 0, order: str = "last_seen", **filters: Any
    ) -> list[ErrorRecord]:
        """List records, most recent first.

        Args:
            limit: Maximum number of records (``None`` for all).
            offset: Number of records to skip.
            order: Column to sort by, descending: ``last_seen``, ``updated_at`` or ``id``.
            **filters: Equality filters on ``source``, ``project``, ``status``, ``language``,
                ``library`` or ``fingerprint``; ``None`` values are ignored.

        Returns:
            Matching records (without fixes / occurrences).

        Raises:
            ValueError: On an unknown filter or order column.
        """
        if order not in ("last_seen", "updated_at", "id"):
            raise ValueError(f"cannot order by {order!r}")
        where, params = _where(filters)
        sql = f"SELECT * FROM records{where} ORDER BY {order} DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params += [limit, offset]
        return [_row_to_record(r) for r in self.conn.execute(sql, params)]

    def iter_records(self, **filters: Any) -> Iterator[ErrorRecord]:
        """Iterate over all records (optionally filtered), in id order.

        Args:
            **filters: Same equality filters as :meth:`list_records`.

        Yields:
            Records without fixes / occurrences.
        """
        where, params = _where(filters)
        for row in self.conn.execute(f"SELECT * FROM records{where} ORDER BY id", params):
            yield _row_to_record(row)

    def find_by_fingerprint(self, fingerprint: str, **filters: Any) -> list[ErrorRecord]:
        """Return all records with exactly this fingerprint (any project / source).

        Args:
            fingerprint: The fingerprint to look up.
            **filters: Additional equality filters.

        Returns:
            Matching records: your own captured errors before knowledge-base documents, then
            resolved ones first, most recently seen, and by id (a deterministic order: records
            ingested in the same second used to come back in arbitrary order).
        """
        where, params = _where({**filters, "fingerprint": fingerprint})
        rows = self.conn.execute(
            f"SELECT * FROM records{where} ORDER BY source = 'captured' DESC, "
            "status = 'resolved' DESC, last_seen DESC, id",
            params,
        )
        return [_row_to_record(r) for r in rows]

    def find_unresolved_for(self, project: str, command: str) -> ErrorRecord | None:
        """Find the most recent unresolved record that the same command produced in a project.

        Used after a successful ``steb run`` to suggest linking the change as the fix.

        Args:
            project: Project name.
            command: The command line.

        Returns:
            The record, or ``None``.
        """
        row = self.conn.execute(
            """
            SELECT r.* FROM records r JOIN occurrences o ON o.record_id = r.id
            WHERE r.project = ? AND o.command = ? AND r.status = 'unresolved'
            ORDER BY o.id DESC LIMIT 1
            """,
            (project, command),
        ).fetchone()
        return _row_to_record(row) if row else None

    def last_occurrence(self, record_id: int) -> Occurrence | None:
        """Return the most recent occurrence of a record.

        Args:
            record_id: The record id.

        Returns:
            The occurrence, or ``None`` for records without occurrences.
        """
        occ = self.occurrences_for(record_id)
        return occ[-1] if occ else None

    def count(self, **filters: Any) -> int:
        """Count records.

        Args:
            **filters: Same equality filters as :meth:`list_records`.

        Returns:
            Number of matching records.
        """
        where, params = _where(filters)
        return int(self.conn.execute(f"SELECT COUNT(*) FROM records{where}", params).fetchone()[0])

    def ids(self, **filters: Any) -> list[int]:
        """Return the ids of all records matching the filters.

        Args:
            **filters: Same equality filters as :meth:`list_records`.

        Returns:
            Record ids in ascending order.
        """
        where, params = _where(filters)
        rows = self.conn.execute(f"SELECT id FROM records{where} ORDER BY id", params)
        return [int(r[0]) for r in rows]

    def index_state(self) -> dict[int, str]:
        """Return ``{record_id: updated_at}`` for all records (used to sync search indexes).

        Returns:
            The mapping.
        """
        return {int(r[0]): r[1] for r in self.conn.execute("SELECT id, updated_at FROM records")}


def _where(filters: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for key, value in filters.items():
        if key not in _FILTER_COLUMNS:
            raise ValueError(f"unknown filter {key!r}")
        if value is None:
            continue
        if isinstance(value, list | tuple | set):
            vals = [str(v) for v in value]
            clauses.append(f"{key} IN ({','.join('?' * len(vals))})")
            params.extend(vals)
        else:
            clauses.append(f"{key} = ?")
            params.append(str(value))
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _row_to_record(r: sqlite3.Row) -> ErrorRecord:
    return ErrorRecord(
        id=int(r["id"]),
        source=Source(r["source"]),
        project=r["project"],
        fingerprint=r["fingerprint"],
        exception_type=r["exception_type"],
        message=r["message"],
        message_template=r["message_template"],
        raw_text=r["raw_text"],
        normalized_text=r["normalized_text"],
        language=r["language"],
        library=r["library"],
        packages=json.loads(r["packages"] or "{}"),
        os=r["os"],
        python_version=r["python_version"],
        status=Status(r["status"]),
        occurrence_count=int(r["occurrence_count"]),
        first_seen=r["first_seen"],
        last_seen=r["last_seen"],
        content_hash=r["content_hash"],
        title=r["title"],
        url=r["url"],
        solution=r["solution"],
        external_id=r["external_id"],
        tags=json.loads(r["tags"] or "[]"),
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )
