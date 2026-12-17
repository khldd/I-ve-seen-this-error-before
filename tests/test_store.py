from pathlib import Path

import pytest

from steb.ingest.pipeline import process
from steb.store.models import CaptureContext, Source, Status
from steb.store.sqlite import SCHEMA_VERSION, Store

ERR = (
    "Traceback (most recent call last):\n"
    '  File "/home/alice/p/app.py", line 3, in <module>\n'
    "    d['k']\n"
    "KeyError: 'k'\n"
)


def ctx(project: str = "proj", command: str = "python app.py") -> CaptureContext:
    return CaptureContext(
        command=command,
        cwd="/p",
        project=project,
        git_branch="main",
        git_commit="abc1234",
        exit_code=1,
        packages={"pandas": "2.2.0"},
    )


@pytest.fixture
def store() -> Store:
    return Store(":memory:")


def test_schema_version(store: Store) -> None:
    assert store.schema_version == SCHEMA_VERSION


def test_insert_and_get(store: Store) -> None:
    draft, _ = process(ERR, ctx())
    res = store.upsert_error(draft)
    assert res.created and res.content_changed and res.occurrence_count == 1
    rec = store.get(res.record_id)
    assert rec is not None
    assert rec.exception_type == "KeyError"
    assert rec.status == Status.UNRESOLVED
    assert rec.packages == {"pandas": "2.2.0"}
    assert len(rec.occurrences) == 1
    assert "alice" not in rec.raw_text  # redacted before storage


def test_dedup_increments(store: Store) -> None:
    d1, _ = process(ERR, ctx())
    d2, _ = process(ERR.replace("line 3", "line 30"), ctx())
    r1 = store.upsert_error(d1)
    r2 = store.upsert_error(d2)
    assert r1.record_id == r2.record_id
    assert not r2.created and not r2.content_changed
    assert r2.occurrence_count == 2
    rec = store.get(r1.record_id)
    assert rec is not None
    assert rec.occurrence_count == 2 and len(rec.occurrences) == 2
    assert store.count() == 1


def test_same_fingerprint_other_project_is_separate(store: Store) -> None:
    a = store.upsert_error(process(ERR, ctx("a"))[0])
    b = store.upsert_error(process(ERR, ctx("b"))[0])
    assert a.record_id != b.record_id
    fp = store.get(a.record_id).fingerprint  # type: ignore[union-attr]
    assert {r.project for r in store.find_by_fingerprint(fp)} == {"a", "b"}


def test_link_fix_resolves_and_bumps_updated_at(store: Store) -> None:
    rid = store.upsert_error(process(ERR, ctx())[0]).record_id
    before = store.get(rid).updated_at  # type: ignore[union-attr]
    store.conn.execute("UPDATE records SET updated_at = '2000-01-01' WHERE id = ?", (rid,))
    fix = store.link_fix(rid, commit_sha="deadbeef", note="use .get()")
    rec = store.get(rid)
    assert rec is not None
    assert rec.status == Status.RESOLVED
    assert rec.fixes[0].id == fix.id and rec.fixes[0].note == "use .get()"
    assert rec.updated_at >= before
    store.remove_fix(fix.id)
    assert store.get(rid).status == Status.UNRESOLVED  # type: ignore[union-attr]


def test_link_fix_validation(store: Store) -> None:
    with pytest.raises(ValueError):
        store.link_fix(1)
    with pytest.raises(KeyError):
        store.link_fix(999, note="x")


def test_delete_cascades(store: Store) -> None:
    rid = store.upsert_error(process(ERR, ctx())[0]).record_id
    store.link_fix(rid, note="n")
    assert store.delete(rid)
    assert store.get(rid) is None
    assert store.conn.execute("SELECT COUNT(*) FROM fixes").fetchone()[0] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM occurrences").fetchone()[0] == 0
    assert not store.delete(rid)


def test_find_unresolved_for(store: Store) -> None:
    rid = store.upsert_error(process(ERR, ctx())[0]).record_id
    found = store.find_unresolved_for("proj", "python app.py")
    assert found is not None and found.id == rid
    assert store.find_unresolved_for("proj", "python other.py") is None
    store.link_fix(rid, note="x")
    assert store.find_unresolved_for("proj", "python app.py") is None


def test_external_documents_update_in_place(store: Store) -> None:
    def doc(answer: str):
        return process(
            "ModuleNotFoundError: No module named 'yaml'",
            source=Source.STACKOVERFLOW,
            project="",
            title="No module named yaml",
            url="https://stackoverflow.com/q/1",
            solution=answer,
            external_id="so:1",
        )[0]

    r1 = store.upsert_error(doc("pip install pyyaml"))
    r2 = store.upsert_error(doc("pip install pyyaml"))
    assert r1.record_id == r2.record_id and not r2.content_changed
    r3 = store.upsert_error(doc("pip install PyYAML (the package name differs)"))
    assert r3.record_id == r1.record_id and r3.content_changed
    rec = store.get(r1.record_id)
    assert rec is not None and rec.status == Status.RESOLVED
    assert "differs" in (rec.solution or "")
    # A second question with the same error text is a separate document.
    other = doc("x")
    other.external_id = "so:2"
    assert store.upsert_error(other).created


def test_list_filters(store: Store) -> None:
    store.upsert_error(process(ERR, ctx("a"))[0])
    store.upsert_error(process("ValueError: bad", ctx("b"))[0])
    assert store.count(project="a") == 1
    assert len(store.list_records(project=["a", "b"])) == 2
    assert len(store.list_records(status=Status.UNRESOLVED, limit=1)) == 1
    with pytest.raises(ValueError):
        store.list_records(bogus=1)
    assert set(store.index_state()) == {1, 2}


def test_file_database_persists(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "steb.db"
    with Store(path) as s:
        s.upsert_error(process(ERR, ctx())[0])
    with Store(path) as s:
        assert s.count() == 1


def test_find_by_fingerprint_puts_own_errors_first_and_is_deterministic() -> None:
    from steb.ingest.pipeline import process
    from steb.store.models import CaptureContext, Source
    from steb.store.sqlite import Store

    store = Store(":memory:")
    text = "ZeroDivisionError: division by zero"
    ids = []
    for i in range(3):
        draft, _ = process(
            text, None, source=Source.STACKOVERFLOW, project="", external_id=f"so:{i}"
        )
        ids.append(store.upsert_error(draft).record_id)
    draft, _ = process(text, CaptureContext(project="p"))
    own = store.upsert_error(draft).record_id
    found = [r.id for r in store.find_by_fingerprint(draft.fingerprint)]
    assert found == [own, *ids]
