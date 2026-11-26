# eval/

Benchmarks for steb (requirement R4), in the format of the course labs (`labs/05-Evaluation`).

- `bug_zoo/` — 30 small scripts that crash on purpose (`cases/<id>/buggy.py`, `fixed.py`) and
  `catalog.json` (category, exception, reference fix, rename map). 24 go into the memory, 6 are
  held out.
- `datasets/` — frozen, tracked in git: `questions.jsonl` (150 questions), `qrels.json` (relevant
  memory record per question, empty for unanswerable ones), `memory.json` (bug id -> error id),
  `questions.meta.json` (Python version used).
- `scripts/` — run from the repository root, in this order:
  1. `01-generate_questions.py` runs the zoo in 5 variants and writes `questions.jsonl`;
  2. `02-building_qrels.py` builds the memory (`data/zoo.db`) and writes `qrels.json`;
  3. `03-benchmarking_retrieval.py` computes recall / precision @k and MRR per strategy.
- `results/` — results files with date and git commit, tracked in git. **Every number in the
  report must come from a file here.**

The logic lives in `src/steb/zoo` (tested in `tests/test_zoo.py`); the scripts are thin and
read like the lab scripts.
