"""Tests for the Phase 2 bug zoo and evaluation dataset."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZOO = ROOT / "eval" / "bug_zoo"


def test_bug_zoo_manifest_references_existing_scripts() -> None:
    manifest = json.loads((ZOO / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["runtime"] == "Python >=3.11"
    assert len(manifest["cases"]) == 6
    for case in manifest["cases"]:
        assert (ZOO / case["trigger"]).is_file()
        assert (ZOO / case["fixed"]).is_file()


def test_fixed_bug_zoo_scripts_exit_successfully() -> None:
    manifest = json.loads((ZOO / "manifest.json").read_text(encoding="utf-8"))
    for case in manifest["cases"]:
        result = subprocess.run(
            [sys.executable, str(ZOO / case["fixed"])],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, case["id"]


def test_v1_dataset_and_qrels_are_consistent() -> None:
    manifest = json.loads((ZOO / "manifest.json").read_text(encoding="utf-8"))
    bug_ids = {case["id"] for case in manifest["cases"]}
    dataset = ROOT / "eval" / "datasets" / "bug_zoo_v1.jsonl"
    queries = [
        json.loads(line)
        for line in dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(queries) == 18
    query_ids = {query["id"] for query in queries}
    assert len(query_ids) == 18
    assert all(query["bug_id"] in bug_ids for query in queries)

    qrels_path = ROOT / "eval" / "datasets" / "qrels_v1.tsv"
    lines = qrels_path.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == ["query_id", "document_id", "relevance"]
    judged = {
        (columns[0], columns[1], columns[2])
        for line in lines[1:]
        if (columns := line.split("\t"))
    }
    assert len(judged) == 18
    assert {query_id for query_id, _, _ in judged} == query_ids
