"""Step 1: generate the question set from the bug zoo.

Like labs/05-Evaluation/01-generate_questions.py, but no LLM is needed: every question is a
REAL error produced by running a bug of the zoo in a different circumstance (other folder,
Windows paths, other line numbers, renamed functions...). So the ground truth is exact.

Run from the repository root:   uv run python eval/scripts/01-generate_questions.py
"""

import platform
from datetime import date
from pathlib import Path

from steb.zoo.build import build_questions, write_json, write_jsonl
from steb.zoo.catalog import load_catalog

DATASETS = Path(__file__).resolve().parents[1] / "datasets"
OUTPUT_FILE = DATASETS / "questions.jsonl"
META_FILE = DATASETS / "questions.meta.json"


# 1. Load the bugs of the zoo

cases = load_catalog()
print(f"{len(cases)} bugs in the zoo, {sum(c.in_memory for c in cases)} go into the memory.")


# 2. Run every bug in every variant: each run gives one question

questions = build_questions(cases)


# 3. Save

write_jsonl(OUTPUT_FILE, questions)

answerable = sum(q["kind"] == "answerable" for q in questions)
write_json(
    META_FILE,
    {
        "questions": len(questions),
        "answerable": answerable,
        "unanswerable": len(questions) - answerable,
        "bugs": len(cases),
        "generated_on": date.today().isoformat(),
        "python": platform.python_version(),
        "platform": platform.system(),
        "note": "Error texts are real Python output; they depend on the Python version.",
    },
)
print(f"{len(questions)} questions saved in {OUTPUT_FILE} ({answerable} answerable).")
