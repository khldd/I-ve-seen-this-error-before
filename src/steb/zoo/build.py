"""Build the personal memory, the question set and the relevance judgments from the zoo.

Output formats follow the course labs (``labs/05-Evaluation``):

    * ``questions.jsonl``: one JSON object per line with ``query_id`` (``Q001``...),
      ``question`` (here: the error text), ``answer`` (the reference fix) and ``source``
      (here: the bug id), plus ``kind``, ``category``, ``variant`` and ``exc_type``;
    * ``qrels.json``: ``{query_id: [ids of the relevant records]}``. A record id is the error id
      in the SQLite memory, as a string. An unanswerable question has an empty list.
"""

import json
import sys
import tempfile
from pathlib import Path

from steb.capture.runner import run_and_capture
from steb.store.database import ErrorStore
from steb.zoo.catalog import BugCase
from steb.zoo.variants import VARIANTS, make_query

KIND_ANSWERABLE = "answerable"
KIND_UNANSWERABLE = "unanswerable"


class MemoryBuildError(RuntimeError):
    """Raised when a bug cannot be recorded into the memory as expected."""


def build_memory(store: ErrorStore, cases: list[BugCase]) -> dict[str, int]:
    """Record every in-memory bug and its fix, as a developer who hit and fixed it would.

    The bug is run with ``run_and_capture`` (the code behind ``steb run``) so the memory
    contains exactly what steb really stores. Held-out bugs (``in_memory`` false) are skipped.

    Args:
        store: An empty store to fill.
        cases: The bugs of the catalog.

    Returns:
        ``{bug id: error id}`` for the bugs that were recorded.

    Raises:
        MemoryBuildError: If a bug did not fail, or two bugs got the same fingerprint (the
            fingerprint would then be unable to tell them apart).
    """
    error_ids: dict[str, int] = {}
    for case in cases:
        if not case.in_memory:
            continue
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "main.py"
            script.write_text(
                case.buggy_path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
            )
            captured = run_and_capture([sys.executable, "main.py"], store, cwd=Path(folder))
        if captured.recorded is None:
            message = f"bug {case.id} did not fail, nothing was recorded"
            raise MemoryBuildError(message)
        if not captured.recorded.is_new:
            message = f"bug {case.id} has the same fingerprint as another bug"
            raise MemoryBuildError(message)
        error_ids[case.id] = captured.recorded.error_id
        store.add_fix(captured.recorded.error_id, note=case.fix_note)
    return error_ids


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


def build_qrels(
    questions: list[dict[str, object]], error_ids: dict[str, int]
) -> dict[str, list[str]]:
    """Say which memory record answers each question.

    Args:
        questions: The question set.
        error_ids: ``{bug id: error id}`` from ``build_memory``.

    Returns:
        ``{query_id: [error id as text]}``; the list is empty for unanswerable questions.
    """
    qrels: dict[str, list[str]] = {}
    for question in questions:
        bug_id = str(question["source"])
        qrels[str(question["query_id"])] = (
            [str(error_ids[bug_id])] if question["kind"] == KIND_ANSWERABLE else []
        )
    return qrels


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
