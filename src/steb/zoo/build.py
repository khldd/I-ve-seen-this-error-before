"""Build the personal memory and the benchmark dataset from the bug zoo.

Two outputs:

    * ``questions.jsonl`` (frozen, made by ``eval/scripts/01-generate_questions.py``): one JSON
      object per line with ``query_id`` (``Q001``...), ``question`` (the error text), ``answer``
      (the reference fix), ``source`` (the bug id), ``kind``, ``category``, ``variant`` and
      ``exc_type``;
    * a benchmark dataset in the format of :mod:`steb.retrieval.benchmark`: ``corpus.jsonl``
      holds the *original* error of every in-memory bug (what the developer hit the first time,
      with the fix they wrote down) and ``queries.jsonl`` the 150 questions with the bug ids that
      answer them (an empty list for held-out bugs: steb should abstain).

``build_memory`` fills a real steb store with the in-memory bugs and their fixes, exactly as
``steb run`` + ``steb fix`` would, which is what the demo uses.
"""

import json
import sys
from pathlib import Path

from steb.capture.service import capture_command
from steb.store.sqlite import Store
from steb.zoo.catalog import BugCase
from steb.zoo.variants import ORIGINAL, VARIANTS, make_query

KIND_ANSWERABLE = "answerable"
KIND_UNANSWERABLE = "unanswerable"
ZOO_PROJECT = "bug-zoo"


class MemoryBuildError(RuntimeError):
    """Raised when a bug cannot be recorded into the memory as expected."""


def original_errors(cases: list[BugCase]) -> dict[str, str]:
    """Run every in-memory bug once, unchanged, and return its error text.

    Args:
        cases: The bugs of the catalog.

    Returns:
        ``{bug id: error text}`` for the bugs that go into the memory.
    """
    return {case.id: make_query(case, ORIGINAL) for case in cases if case.in_memory}


def build_memory(store: Store, cases: list[BugCase]) -> dict[str, int]:
    """Record every in-memory bug and its fix, as a developer who hit and fixed it would.

    Each buggy script is run from its real location through :func:`capture_command`, the code
    behind ``steb run``, so running ``steb run -- python eval/bug_zoo/cases/<id>/buggy.py``
    later is recognized as the same error. The bug's reference fix is then linked as
    ``steb fix`` would. Held-out bugs (``in_memory`` false) are skipped.

    Args:
        store: The store to fill.
        cases: The bugs of the catalog.

    Returns:
        ``{bug id: record id}``.

    Raises:
        MemoryBuildError: If a bug did not fail, or two bugs were merged into one record (the
            fingerprint would then be unable to tell them apart).
    """
    record_ids: dict[str, int] = {}
    for case in cases:
        if not case.in_memory:
            continue
        outcome = capture_command(
            [sys.executable, str(case.buggy_path)], store, cwd=str(case.folder), echo=False
        )
        if outcome.record is None:
            message = f"bug {case.id} did not fail, nothing was recorded"
            raise MemoryBuildError(message)
        if outcome.record.id in record_ids.values():
            message = f"bug {case.id} was merged into an existing record"
            raise MemoryBuildError(message)
        record_ids[case.id] = outcome.record.id
        if not store.fixes_for(outcome.record.id):
            store.link_fix(outcome.record.id, note=case.fix_note)
    return record_ids


def build_questions(cases: list[BugCase]) -> list[dict[str, object]]:
    """Create the question set: every bug seen again in every variant.

    Bugs in the memory give *answerable* questions; held-out bugs give *unanswerable* ones
    (steb should say it has not seen the error).

    Args:
        cases: The bugs of the catalog.

    Returns:
        The questions, in a fixed order, with ids ``Q001``, ``Q002``...
    """
    questions: list[dict[str, object]] = []
    for case in cases:
        for variant in VARIANTS:
            answerable = case.in_memory
            questions.append(
                {
                    "query_id": f"Q{len(questions) + 1:03d}",
                    "question": make_query(case, variant),
                    "answer": case.fix_note if answerable else None,
                    "source": case.id,
                    "kind": KIND_ANSWERABLE if answerable else KIND_UNANSWERABLE,
                    "category": case.category,
                    "variant": variant.name,
                    "exc_type": case.exc_type,
                }
            )
    return questions


def build_benchmark_dataset(
    cases: list[BugCase],
    questions: list[dict[str, object]],
    originals: dict[str, str] | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Turn the zoo and the question set into a retrieval benchmark dataset.

    Args:
        cases: The bugs of the catalog.
        questions: The frozen question set.
        originals: ``{bug id: error text}``; computed with :func:`original_errors` if omitted.

    Returns:
        ``(corpus rows, query rows)`` in the :mod:`steb.retrieval.benchmark` format.
    """
    originals = originals if originals is not None else original_errors(cases)
    corpus: list[dict[str, object]] = [
        {
            "doc_id": case.id,
            "text": originals[case.id],
            "source": "captured",
            "project": ZOO_PROJECT,
            "language": "python",
            "category": case.category,
            "fix_note": case.fix_note,
        }
        for case in cases
        if case.in_memory
    ]
    queries: list[dict[str, object]] = [
        {
            "qid": q["query_id"],
            "query": q["question"],
            "relevant": [q["source"]] if q["kind"] == KIND_ANSWERABLE else [],
            "category": q["category"],
            "variant": q["variant"],
            "answer": q["answer"],
        }
        for q in questions
    ]
    return corpus, queries


def message_only(error_text: str) -> str:
    """Keep only the last line of an error (``KeyError: 'timeout'``), as people often paste it.

    Args:
        error_text: A full error text.

    Returns:
        Its last non-empty line.
    """
    lines = [line for line in error_text.strip().splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def harder_queries(queries: list[dict[str, object]]) -> list[dict[str, object]]:
    """Add a message-only copy of every query (no traceback, no frames: much less to match on).

    Args:
        queries: Query rows from :func:`build_benchmark_dataset`.

    Returns:
        The original rows followed by their ``message`` variants (qid suffixed with ``m``).
    """
    extra = [
        {**q, "qid": f"{q['qid']}m", "query": message_only(str(q["query"])), "variant": "message"}
        for q in queries
    ]
    return [*queries, *extra]


def kb_distractors(path: Path) -> list[dict[str, object]]:
    """Read a Stack Overflow knowledge file and turn it into benchmark corpus rows.

    In the harder benchmark these documents are distractors: the questions are about the
    developer's own past errors, so a Stack Overflow post never counts as the right answer.

    Args:
        path: A JSON Lines file written by ``eval/scripts/fetch_stackoverflow.py``.

    Returns:
        Corpus rows with ``source`` ``stackoverflow``.
    """
    rows = read_jsonl(path)
    return [
        {
            "doc_id": f"so-{row['id']}",
            "text": f"{row['title']}\n\n{row['body']}",
            "source": "stackoverflow",
            "title": row["title"],
            "url": row.get("url"),
            "solution": row.get("answer"),
            "external_id": f"stackoverflow:{row['id']}",
            "category": "kb",
        }
        for row in rows
    ]


def write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    """Write one JSON object per line (UTF-8, Unix line ends)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict[str, object]]:
    """Read a file written by ``write_jsonl``."""
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def write_json(path: Path, data: object) -> None:
    """Write a JSON file with indentation (UTF-8, Unix line ends)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
