"""Tests for Phase 3 external knowledge ingestion."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from steb.ingest.external import load_external_documents
from steb.store.database import ErrorStore


@pytest.fixture
def store() -> Iterator[ErrorStore]:
    with ErrorStore(":memory:") as opened:
        yield opened


def test_load_json_object_and_array(tmp_path: Path) -> None:
    object_path = tmp_path / "one.json"
    object_path.write_text(
        json.dumps({"id": 42, "url": "https://example.com/42", "title": "Fix", "body": "Details"}),
        encoding="utf-8",
    )
    documents = load_external_documents(object_path)
    assert documents[0]["source_id"] == "42"
    assert documents[0]["source_url"] == "https://example.com/42"

    array_path = tmp_path / "many.json"
    array_path.write_text(
        json.dumps([{"source_id": "a", "title": "A", "text": "One"}]),
        encoding="utf-8",
    )
    assert load_external_documents(array_path)[0]["source_id"] == "a"


def test_load_jsonl_rejects_missing_ids(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps({"title": "No id", "body": "Missing"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no source id"):
        load_external_documents(path)


def test_incremental_ingestion_is_insert_update_unchanged(store: ErrorStore) -> None:
    document = {
        "source_id": "so-1",
        "source_url": "https://example.com/q/1",
        "title": "Missing key",
        "body": "Use get",
        "author": "Ada",
        "license": "CC BY-SA",
        "updated_at": "2026-12-01",
    }
    first = store.ingest_knowledge("stackoverflow", [document])
    assert (first.inserted, first.updated, first.unchanged) == (1, 0, 0)

    unchanged = store.ingest_knowledge("stackoverflow", [document])
    assert (unchanged.inserted, unchanged.updated, unchanged.unchanged) == (0, 0, 1)

    changed = {**document, "body": "Use get with a default"}
    updated = store.ingest_knowledge("stackoverflow", [changed])
    assert (updated.inserted, updated.updated, updated.unchanged) == (0, 1, 0)
    record = store.list_knowledge("stackoverflow")[0]
    assert record.body == "Use get with a default"


def test_ingested_secrets_are_redacted_and_pruned(store: ErrorStore) -> None:
    keep = {
        "source_id": "gh-1",
        "source_url": "https://example.com/gh/1",
        "title": "Secret",
        "body": "Password=hunter2",
        "author": None,
        "license": "repository",
        "updated_at": None,
    }
    removed = {
        "source_id": "gh-2",
        "title": "Old",
        "body": "Delete me",
        "source_url": None,
        "author": None,
        "license": None,
        "updated_at": None,
    }
    store.ingest_knowledge("github", [keep, removed])
    pruned = store.ingest_knowledge("github", [keep], prune_missing=True)
    assert pruned.deleted == 1
    records = store.list_knowledge("github")
    assert len(records) == 1
    assert "hunter2" not in records[0].body
    assert "[REDACTED:" in records[0].body
