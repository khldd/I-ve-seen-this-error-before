# finetune/ — embedding fine-tuning experiment (requirement R7)

Question: does fine-tuning the small embedding model on error/fix data improve retrieval of
*your own* past errors, compared with the base model?

| Step | Command | Output |
|---|---|---|
| 1. Prepare triplets | `uv run --group finetune python finetune/prepare.py` | `finetune/data/train.jsonl` (gitignored), `finetune/data/test_bugs.json` (tracked split) |
| 2. Train | `uv run --group finetune python finetune/train.py` | `finetune/outputs/model` (gitignored) |
| 3. Compare | `uv run python finetune/compare.py` | `eval/results/finetune_<timestamp>.json` |

- **Base model**: `sentence-transformers/all-MiniLM-L6-v2` (steb's default `EMBEDDING_MODEL`).
- **Training data** (`prepare.py`): (query, positive, hard negative) triplets from (a) the bug-zoo
  variants of the *train* half of the in-memory bugs (positive = the bug's original error, hard
  negative = another train bug, same exception type when possible) and (b) Stack Overflow
  (query = last exception line of the question, positive = the question, hard negative = the
  lexically closest question with the same exception type).
- **Split by fingerprint cluster**: one bug = one cluster; the 24 in-memory bugs are split 12/12
  with a fixed seed, so no variant of a test bug is ever seen in training. The 6 held-out bugs
  are only used as unanswerable test queries.
- **Loss**: MultipleNegativesRankingLoss (in-batch negatives + the mined hard negative), 3 epochs,
  batch 32, lr 2e-5, no duplicate texts per batch. Runs on CPU in about 15 minutes.
- **Evaluation** (`compare.py`): the `zoo_hard` corpus (24 memory records + ~400 Stack Overflow
  distractors), queries restricted to test and held-out bugs (full tracebacks and message-only),
  same harness and metrics as `eval/` for both models.

To use the fine-tuned model in steb, set `EMBEDDING_MODEL=finetune/outputs/model` in `.env` and
run `uv run steb index` (the dense index re-embeds when the model changes).
