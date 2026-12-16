"""Validate the Phase 2 bug zoo and frozen v1 dataset."""

import json
import sys
from pathlib import Path


def fail(message: str) -> None:
    """Print a validation error and exit non-zero."""
    print(f"validation failed: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    """Check file references and query/qrel consistency."""
    root = Path(__file__).resolve().parents[2]
    zoo = root / "eval" / "bug_zoo"
    manifest = json.loads((zoo / "manifest.json").read_text(encoding="utf-8"))
    cases = manifest["cases"]
    ids = {case["id"] for case in cases}
    if len(ids) != len(cases):
        fail("duplicate bug ids in manifest")
    for case in cases:
        for key in ("trigger", "fixed"):
            path = zoo / case[key]
            if not path.is_file():
                fail(f"missing {key} file: {case[key]}")

    dataset_path = root / "eval" / "datasets" / "bug_zoo_v1.jsonl"
    queries = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(queries) != 18:
        fail("v1 dataset must contain 18 questions")
    query_ids = {query["id"] for query in queries}
    if len(query_ids) != len(queries):
        fail("duplicate query ids")
    if any(query["bug_id"] not in ids for query in queries):
        fail("query references an unknown bug id")

    qrels_path = root / "eval" / "datasets" / "qrels_v1.tsv"
    lines = qrels_path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "query_id\tdocument_id\trelevance":
        fail("invalid qrels header")
    judged = set()
    for line in lines[1:]:
        query_id, document_id, relevance = line.split("\t")
        if query_id not in query_ids:
            fail(f"qrels references unknown query {query_id}")
        if document_id not in ids:
            fail(f"qrels references unknown document {document_id}")
        if relevance != "1":
            fail(f"invalid relevance value for {query_id}")
        judged.add(query_id)
    if judged != query_ids:
        fail("every query must have exactly one relevant bug")
    print(f"Phase 2 data valid: {len(cases)} bugs, {len(queries)} questions")


if __name__ == "__main__":
    main()
