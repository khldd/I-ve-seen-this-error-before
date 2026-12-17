"""External knowledge base ingestion: Stack Overflow Q&A and GitHub issues (Phase 3).

Documents come from JSON or JSON Lines files (see ``eval/scripts/fetch_stackoverflow.py``).
Each document is one object with an ``id`` and at least a ``title`` or a ``body``::

    {"id": 12345, "title": "...", "body": "<question text with the traceback>",
     "answer": "<accepted answer or fix>", "url": "https://stackoverflow.com/q/12345",
     "tags": ["python", "pandas"], "author": "...", "license": "CC BY-SA 4.0",
     "packages": {"pandas": "2.2.3"}}

Ingestion is incremental and idempotent:

* every document goes through the normal pipeline (redaction first, then parsing,
  normalization and fingerprinting), so only redacted text is stored or embedded;
* a document is identified by ``<source>:<id>``; re-ingesting an unchanged document is a
  no-op, a changed one (different content hash) is updated in place and re-embedded on the next
  index sync;
* with ``prune=True``, documents of that source that are no longer in the file are deleted
  from the store (the search indexes drop them on the next sync).

Attribution required by the CC BY-SA license (author, license, link) is kept with the record.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from steb.ingest.pipeline import process
from steb.store.models import Source
from steb.store.sqlite import Store

SUPPORTED_SOURCES = ("stackoverflow", "github")


@dataclass(frozen=True)
class ExternalDocument:
    """One document of an external knowledge source, before redaction.

    Attributes:
        source_id: Identifier in the source (question id, ``owner/repo#123``).
        title: Question / issue title.
        body: Question / issue text, usually containing the error.
        answer: Accepted answer, or the description of the fix.
        url: Link to the original.
        tags: Tags of the question / labels of the issue.
        author: Author of the answer, for attribution.
        license: License of the content.
        packages: Package versions mentioned by the document, if known.
    """

    source_id: str
    title: str | None = None
    body: str | None = None
    answer: str | None = None
    url: str | None = None
    tags: tuple[str, ...] = ()
    author: str | None = None
    license: str | None = None
    packages: dict[str, str] | None = None


@dataclass(frozen=True)
class IngestResult:
    """Counts from one incremental ingestion run."""

    inserted: int
    updated: int
    unchanged: int
    deleted: int


def load_external_documents(path: str | Path) -> list[ExternalDocument]:
    """Load documents from a JSON array, a single JSON object or a JSON Lines file.

    Args:
        path: The file.

    Returns:
        The documents, in file order.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the file is empty, is not valid JSON, or a document has no id or text.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"knowledge file not found: {file_path}")
    stripped = file_path.read_text(encoding="utf-8").strip()
    if not stripped:
        raise ValueError("knowledge file must not be empty")
    try:
        if file_path.suffix.lower() == ".jsonl":
            values = [json.loads(line) for line in stripped.splitlines() if line.strip()]
        else:
            parsed = json.loads(stripped)
            values = parsed if isinstance(parsed, list) else [parsed]
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {file_path}: {exc.msg}") from exc

    documents: list[ExternalDocument] = []
    seen: set[str] = set()
    for index, value in enumerate(values, start=1):
        if not isinstance(value, dict):
            raise ValueError(f"document {index} must be a JSON object")
        source_id = value.get("id", value.get("source_id"))
        if not isinstance(source_id, str | int) or not str(source_id).strip():
            raise ValueError(f"document {index} has no id")
        source_id = str(source_id).strip()
        if source_id in seen:
            raise ValueError(f"duplicate document id {source_id!r}")
        seen.add(source_id)
        title = _optional_string(value, "title")
        body = _optional_string(value, "body", "text", "question")
        if not (title or body):
            raise ValueError(f"document {source_id!r} has neither title nor body")
        tags = value.get("tags") or []
        packages = value.get("packages")
        documents.append(
            ExternalDocument(
                source_id=source_id,
                title=title,
                body=body,
                answer=_optional_string(value, "answer", "solution", "fix"),
                url=_optional_string(value, "url", "source_url", "link"),
                tags=tuple(str(t) for t in tags) if isinstance(tags, list) else (),
                author=_optional_string(value, "author"),
                license=_optional_string(value, "license"),
                packages={str(k): str(v) for k, v in packages.items()}
                if isinstance(packages, dict)
                else None,
            )
        )
    return documents


def _optional_string(value: dict[str, Any], *keys: str) -> str | None:
    """Return the first non-empty string among several accepted keys."""
    for key in keys:
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            return item
    return None


def _solution_with_attribution(doc: ExternalDocument) -> str | None:
    """Append the attribution line required by CC BY-SA to the answer text."""
    if not doc.answer:
        return None
    credits = [part for part in (doc.author and f"by {doc.author}", doc.license) if part]
    if not credits:
        return doc.answer
    return f"{doc.answer.rstrip()}\n\n(Answer {', '.join(credits)})"


def ingest_documents(
    store: Store,
    source: str,
    documents: list[ExternalDocument],
    *,
    prune: bool = False,
) -> IngestResult:
    """Insert, update or (optionally) delete external documents in the store.

    Args:
        store: The store.
        source: ``stackoverflow`` or ``github``.
        documents: Output of :func:`load_external_documents`.
        prune: Delete stored documents of this source that are not in ``documents``.

    Returns:
        How many documents were inserted, updated, left unchanged and deleted.

    Raises:
        ValueError: If the source is not supported.
    """
    if source not in SUPPORTED_SOURCES:
        raise ValueError(f"unsupported source {source!r} (choose: {', '.join(SUPPORTED_SOURCES)})")
    src = Source(source)
    inserted = updated = unchanged = 0
    kept: set[str] = set()
    for doc in documents:
        external_id = f"{source}:{doc.source_id}"
        kept.add(external_id)
        text = "\n\n".join(part for part in (doc.title, doc.body) if part)
        draft, _ = process(
            text,
            None,
            source=src,
            project="",
            title=doc.title,
            url=doc.url,
            solution=_solution_with_attribution(doc),
            external_id=external_id,
            tags=doc.tags,
        )
        if doc.packages:
            draft.packages = dict(doc.packages)
        result = store.upsert_error(draft)
        if result.created:
            inserted += 1
        elif result.content_changed:
            updated += 1
        else:
            unchanged += 1
    deleted = 0
    if prune:
        for record in list(store.iter_records(source=source)):
            if record.external_id not in kept and store.delete(record.id):
                deleted += 1
    return IngestResult(inserted, updated, unchanged, deleted)
