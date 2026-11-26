"""Tests for the bug zoo: catalog, variants, memory, questions, qrels, metrics and baselines.

Some tests really run the zoo scripts with the current Python (like the capture tests do), so
they behave the same on every machine.
"""

import json
from pathlib import Path

import pytest

from steb.capture.runner import extract_error_text
from steb.ingest.fingerprint import parse_error
from steb.store.database import ErrorStore
from steb.zoo.baselines import make_baselines
from steb.zoo.build import (
    KIND_ANSWERABLE,
    KIND_UNANSWERABLE,
    build_memory,
    build_qrels,
    build_questions,
    read_jsonl,
    write_json,
    write_jsonl,
)
from steb.zoo.catalog import BugCase, CatalogError, load_catalog, zoo_root
from steb.zoo.metrics import evaluate, precision, recall, reciprocal_rank
from steb.zoo.variants import (
    ORIGINAL,
    VARIANTS,
    Variant,
    make_query,
    relocate_paths,
    render_source,
    run_script,
)

CASES = load_catalog()
BY_ID = {case.id: case for case in CASES}


def small_zoo(tmp_path: Path) -> list[BugCase]:
    """Build a two-bug zoo (one in memory, one held out) in a temporary folder."""
    entries = []
    for bug_id, in_memory, body in (
        ("kept", True, "d = {}\nd['timeout']\n"),
        ("held_out", False, "int('abc')\n"),
    ):
        folder = tmp_path / "cases" / bug_id
        folder.mkdir(parents=True)
        (folder / "buggy.py").write_text(body, encoding="utf-8")
        (folder / "fixed.py").write_text("pass\n", encoding="utf-8")
        entries.append(
            {
                "id": bug_id,
                "category": "demo",
                "exc_type": "KeyError" if in_memory else "ValueError",
                "in_memory": in_memory,
                "fix_note": f"fix for {bug_id}",
                "rename": {},
            }
        )
    (tmp_path / "catalog.json").write_text(json.dumps(entries), encoding="utf-8")
    return load_catalog(tmp_path)


# ---------------------------------------------------------------- catalog


def test_catalog_has_the_expected_shape() -> None:
    assert len(CASES) == 30
    assert sum(case.in_memory for case in CASES) == 24
    assert len({case.id for case in CASES}) == len(CASES)


def test_catalog_rejects_a_duplicate_id(tmp_path: Path) -> None:
    small_zoo(tmp_path)
    entries = json.loads((tmp_path / "catalog.json").read_text(encoding="utf-8"))
    (tmp_path / "catalog.json").write_text(json.dumps([*entries, entries[0]]), encoding="utf-8")
    with pytest.raises(CatalogError, match="duplicate"):
        load_catalog(tmp_path)


def test_catalog_rejects_a_missing_script(tmp_path: Path) -> None:
    cases = small_zoo(tmp_path)
    cases[0].fixed_path.unlink()
    with pytest.raises(CatalogError, match="missing file"):
        load_catalog(tmp_path)


def test_default_zoo_root_exists() -> None:
    assert (zoo_root() / "catalog.json").is_file()


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
def test_every_bug_fails_as_declared_and_its_fix_works(case: BugCase) -> None:
    exit_code, output, _ = run_script(case.buggy_path.read_text(encoding="utf-8"), "main.py")
    assert exit_code != 0
    assert parse_error(extract_error_text(output)).exc_type == case.exc_type

    fixed_code, fixed_output, _ = run_script(case.fixed_path.read_text(encoding="utf-8"), "main.py")
    assert fixed_code == 0, fixed_output


def test_every_rename_targets_an_identifier_of_the_script() -> None:
    for case in CASES:
        source = case.buggy_path.read_text(encoding="utf-8")
        for old in case.rename:
            assert old in source, f"{case.id}: {old} not in buggy.py"


# ---------------------------------------------------------------- variants


def test_render_source_pads_and_renames() -> None:
    case = BY_ID["key_error_config"]
    variant = Variant("v", pad=3, rename=True)
    source = render_source(case, variant)
    assert source.startswith("# padding line\n" * 3)
    assert "read_timeout" in source
    assert "get_timeout" not in source


def test_render_source_original_is_the_script_itself() -> None:
    case = BY_ID["key_error_config"]
    assert render_source(case, ORIGINAL) == case.buggy_path.read_text(encoding="utf-8")


def test_relocate_paths_posix_and_windows() -> None:
    text = 'File "/tmp/tmpabcd1234/main.py", line 3, in <module>\nFile "/usr/lib/x.py", line 1'
    posix = relocate_paths(text, "/tmp/tmpabcd1234", Variant("p", root="/home/maria/work"))
    assert 'File "/home/maria/work/main.py"' in posix
    assert 'File "/usr/lib/x.py"' in posix  # outside the script folder: untouched
    windows = relocate_paths(
        text, "/tmp/tmpabcd1234", Variant("w", root="C:\\Users\\Omar\\app", windows=True)
    )
    assert 'File "C:\\Users\\Omar\\app\\main.py"' in windows


def test_relocate_paths_without_root_changes_nothing() -> None:
    text = 'File "/tmp/x/main.py", line 3'
    assert relocate_paths(text, "/tmp/x", Variant("same")) == text


def test_make_query_changes_line_numbers_and_paths() -> None:
    case = BY_ID["key_error_config"]
    plain = make_query(case, Variant("plain"))
    moved = make_query(case, Variant("m", root="/home/maria/work", pad=10))
    assert "/home/maria/work/main.py" in moved
    assert "line 9, in get_timeout" in plain
    assert "line 19, in get_timeout" in moved


def test_make_query_fails_if_the_script_succeeds(tmp_path: Path) -> None:
    cases = small_zoo(tmp_path)
    cases[0].buggy_path.write_text("pass\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="did not fail"):
        make_query(cases[0], ORIGINAL)


# ---------------------------------------------------------------- memory, questions, qrels


def test_build_memory_records_bugs_with_fixes_and_skips_held_out(tmp_path: Path) -> None:
    cases = small_zoo(tmp_path)
    with ErrorStore(":memory:") as store:
        error_ids = build_memory(store, cases)
        assert list(error_ids) == ["kept"]
        assert store.fixes_for(error_ids["kept"])[0].note == "fix for kept"
        assert len(store.list_errors()) == 1


def test_build_memory_detects_two_bugs_with_one_fingerprint(tmp_path: Path) -> None:
    cases = small_zoo(tmp_path)
    twin = cases[0]
    clone = BugCase(**{**{s: getattr(twin, s) for s in twin.__slots__}, "id": "twin"})
    with ErrorStore(":memory:") as store, pytest.raises(RuntimeError, match="same fingerprint"):
        build_memory(store, [twin, clone])


def test_build_questions_and_qrels(tmp_path: Path) -> None:
    cases = small_zoo(tmp_path)
    questions = build_questions(cases)
    assert len(questions) == 2 * len(VARIANTS)
    assert [q["query_id"] for q in questions][:2] == ["Q001", "Q002"]

    kept = [q for q in questions if q["source"] == "kept"]
    assert {q["kind"] for q in kept} == {KIND_ANSWERABLE}
    assert kept[0]["answer"] == "fix for kept"
    held = [q for q in questions if q["source"] == "held_out"]
    assert {q["kind"] for q in held} == {KIND_UNANSWERABLE}
    assert held[0]["answer"] is None

    qrels = build_qrels(questions, {"kept": 7})
    assert qrels["Q001"] == ["7"]
    assert all(qrels[str(q["query_id"])] == [] for q in held)


def test_jsonl_roundtrip(tmp_path: Path) -> None:
    rows: list[dict[str, object]] = [{"query_id": "Q001", "question": "naïve café"}]
    write_jsonl(tmp_path / "q.jsonl", rows)
    assert read_jsonl(tmp_path / "q.jsonl") == rows
    write_json(tmp_path / "x" / "r.json", {"a": 1})
    assert json.loads((tmp_path / "x" / "r.json").read_text(encoding="utf-8")) == {"a": 1}


# ---------------------------------------------------------------- metrics


def test_precision_and_recall_match_the_course_lab() -> None:
    q_rels = ["3", "9"]
    q_ret = ["1", "3", "4", "9", "7"]
    assert precision(5, q_rels, q_ret) == 2 / 5
    assert recall(5, q_rels, q_ret) == 1.0
    assert recall(2, q_rels, q_ret) == 0.5
    assert recall(3, [], q_ret) == 0


def test_reciprocal_rank() -> None:
    assert reciprocal_rank(["3"], ["1", "3"]) == 0.5
    assert reciprocal_rank(["3"], ["3"]) == 1.0
    assert reciprocal_rank(["3"], ["1", "2"]) == 0.0
    assert reciprocal_rank(["3"], []) == 0.0


def test_evaluate_scores_answerable_and_unanswerable_questions() -> None:
    questions: list[dict[str, object]] = [
        {"query_id": "Q1", "question": "a", "variant": "path", "category": "x"},
        {"query_id": "Q2", "question": "b", "variant": "path", "category": "x"},
        {"query_id": "Q3", "question": "c", "variant": "lines", "category": "y"},
        {"query_id": "Q4", "question": "d", "variant": "lines", "category": "y"},
    ]
    qrels = {"Q1": ["1"], "Q2": ["2"], "Q3": ["3"], "Q4": []}
    answers = {"a": ["1"], "b": ["9", "2"], "c": [], "d": ["5"]}
    result = evaluate(lambda text: answers[text], questions, qrels, ks=(1, 2))

    assert result["n_answerable"] == 3
    assert result["n_unanswerable"] == 1
    assert result["false_accept_rate"] == 1.0
    overall = result["overall"]
    assert overall["recall@1"] == round(1 / 3, 4)
    assert overall["recall@2"] == round(2 / 3, 4)
    assert overall["mrr"] == round((1 + 0.5 + 0) / 3, 4)
    assert result["by_variant"]["path"]["recall@1"] == 0.5
    assert result["by_category"]["y"]["recall@1"] == 0.0


# ---------------------------------------------------------------- baselines (small end to end)


def test_baselines_on_the_real_zoo_have_the_expected_ordering() -> None:
    subset = [
        BY_ID["key_error_config"],
        BY_ID["zero_division_empty_list"],
        BY_ID["key_error_environment"],
    ]
    with ErrorStore(":memory:") as store:
        error_ids = build_memory(store, subset)
        questions = build_questions(subset)
        qrels = build_qrels(questions, error_ids)
        baselines = make_baselines(store)
        results = {name: evaluate(fn, questions, qrels) for name, fn in baselines.items()}

    assert results["raw_text"]["overall"]["recall@1"] == 0.0
    # the path, windows and lines variants keep the same fingerprint; rename and combo change it
    by_variant = results["fingerprint"]["by_variant"]
    for name in ("path", "windows", "lines"):
        assert by_variant[name]["recall@1"] == 1.0
    assert by_variant["combo"]["recall@1"] == 0.0
    # a different KeyError in the held-out bug must not be accepted
    assert results["fingerprint"]["false_accept_rate"] == 0.0


def test_the_frozen_dataset_is_consistent() -> None:
    datasets = zoo_root().parent / "datasets"
    questions = read_jsonl(datasets / "questions.jsonl")
    qrels = json.loads((datasets / "qrels.json").read_text(encoding="utf-8"))
    memory = json.loads((datasets / "memory.json").read_text(encoding="utf-8"))
    assert len(questions) == 30 * len(VARIANTS)
    assert set(qrels) == {q["query_id"] for q in questions}
    for question in questions:
        relevant = qrels[str(question["query_id"])]
        if question["kind"] == KIND_ANSWERABLE:
            assert relevant == [str(memory[str(question["source"])])]
        else:
            assert relevant == []
