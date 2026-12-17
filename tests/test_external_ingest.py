import json
from pathlib import Path

import pytest

from steb.ingest.external import ingest_documents, load_external_documents
from steb.store.sqlite import Store

TRACE = (
    "Traceback (most recent call last):\n"
    '  File "/home/alice/app.py", line 3, in <module>\n'
    "    df.append(row)\n"
    "AttributeError: 'DataFrame' object has no attribute 'append'"
)


def write(path: Path, docs: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(d) for d in docs), encoding="utf-8")
    return path


def doc(i: int, answer: str = "Use pd.concat instead of DataFrame.append.") -> dict:
    return {
        "id": i,
        "title": f"pandas append removed {i}",
        "body": TRACE + f"\nmy key is sk-ant-api03-{'a' * 40}",
        "answer": answer,
        "url": f"https://stackoverflow.com/q/{i}",
        "tags": ["python", "pandas"],
        "author": "bob",
        "license": "CC BY-SA 4.0",
    }


def test_load_accepts_jsonl_json_and_rejects_bad_files(tmp_path: Path) -> None:
    docs = load_external_documents(write(tmp_path / "kb.jsonl", [doc(1), doc(2)]))
    assert [d.source_id for d in docs] == ["1", "2"]
    assert docs[0].tags == ("python", "pandas")
    (tmp_path / "one.json").write_text(json.dumps(doc(3)), encoding="utf-8")
    assert load_external_documents(tmp_path / "one.json")[0].source_id == "3"
    (tmp_path / "empty.json").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        load_external_documents(tmp_path / "empty.json")
    with pytest.raises(ValueError, match="duplicate"):
        load_external_documents(write(tmp_path / "dup.jsonl", [doc(1), doc(1)]))
    with pytest.raises(ValueError, match="no id"):
        load_external_documents(write(tmp_path / "noid.jsonl", [{"title": "x"}]))
    with pytest.raises(FileNotFoundError):
        load_external_documents(tmp_path / "missing.jsonl")


def test_ingest_is_redacted_incremental_and_prunable(tmp_path: Path) -> None:
    store = Store(":memory:")
    docs = load_external_documents(write(tmp_path / "a.jsonl", [doc(1), doc(2)]))
    first = ingest_documents(store, "stackoverflow", docs)
    assert (first.inserted, first.updated, first.unchanged, first.deleted) == (2, 0, 0, 0)

    records = list(store.iter_records(source="stackoverflow"))
    assert {r.external_id for r in records} == {"stackoverflow:1", "stackoverflow:2"}
    rec = records[0]
    assert "sk-ant" not in rec.raw_text and "alice" not in rec.raw_text
    assert rec.exception_type == "AttributeError"
    assert rec.url == "https://stackoverflow.com/q/1"
    assert "CC BY-SA 4.0" in (rec.solution or "") and "bob" in (rec.solution or "")

    again = ingest_documents(store, "stackoverflow", docs)
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, 2)

    changed = load_external_documents(
        write(tmp_path / "b.jsonl", [doc(1, answer="Use pd.concat([df, row]).")])
    )
    result = ingest_documents(store, "stackoverflow", changed, prune=True)
    assert (result.inserted, result.updated, result.deleted) == (0, 1, 1)
    remaining = list(store.iter_records(source="stackoverflow"))
    assert [r.external_id for r in remaining] == ["stackoverflow:1"]
    assert "pd.concat([df, row])" in (remaining[0].solution or "")


def test_ingest_rejects_unknown_source() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        ingest_documents(Store(":memory:"), "reddit", [])


def test_prune_leaves_other_sources_alone(tmp_path: Path) -> None:
    store = Store(":memory:")
    docs = load_external_documents(write(tmp_path / "a.jsonl", [doc(1)]))
    ingest_documents(store, "stackoverflow", docs)
    ingest_documents(store, "github", docs)
    result = ingest_documents(store, "github", [], prune=True)
    assert result.deleted == 1
    assert store.count(source="stackoverflow") == 1
