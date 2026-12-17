# eval/

Benchmarks for steb (requirement R4).

- `bug_zoo/` — reproducible small scripts that trigger common real errors, each with a pinned
  version and a reference fix. Run through `steb run` to build a realistic personal memory.
  *(Phase 2, Haider)*
- `datasets/` — frozen evaluation datasets. Tracked in git.
  - `smoke/` — 12 documents / 16 queries, hand-written, **only** to test the harness
    (`tests/test_benchmark.py`). Never report its numbers.
- `scripts/` — benchmark runners:
  - `run_retrieval.py` — retrieval benchmark (Recall@k, MRR, ablations);
  - `make_smoke_dataset.py` — regenerates `datasets/smoke/`;
  - `run_generation.py` — generation benchmark *(Phase 7, Haider)*.
- `results/` — results files produced by the scripts, each logged with the git commit hash and
  config. Tracked in git. **Every number in the report must come from a file here.**

## Dataset format

A dataset is a directory with `corpus.jsonl` and `queries.jsonl` (one JSON object per line).

`corpus.jsonl` — the memory / knowledge base:

| field | required | meaning |
|---|---|---|
| `doc_id` | yes | stable id referenced by queries |
| `text` | yes | the error text (traceback, message) |
| `source` | no | `captured` (default), `stackoverflow`, `github`, `manual` |
| `project`, `command`, `language` | no | context of captured errors |
| `packages` | no | `{"pandas": "2.2.3"}` |
| `fix_note`, `fix_commit`, `fix_url` | no | a fix to link (captured errors) |
| `title`, `url`, `solution`, `external_id`, `tags` | no | knowledge-base documents |
| `category` | no | error category, for per-category metrics |

`queries.jsonl` — the evaluation questions:

| field | required | meaning |
|---|---|---|
| `qid` | yes | query id |
| `query` | yes | the error text to look up (a variant of a corpus error, or a new one) |
| `relevant` | yes | list of `doc_id`s that answer it; `[]` for unanswerable queries |
| `category` | no | for per-category metrics (`unanswerable` is a good label for the `[]` ones) |
| `packages` | no | the querying environment's package versions |

The harness ingests the corpus through the real pipeline (redaction, fingerprinting,
deduplication), so two corpus documents that deduplicate into one record both count as retrieved
when that record is retrieved. Unanswerable queries are excluded from Recall/MRR; their top-hit
confidence is reported to tune the agent's abstention threshold.

## Running

```bash
uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/<name>
uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/<name> \
    --configs hybrid/normalized,hybrid/raw --embedding-model finetune/outputs/<model>
```

Default configurations: `exact`, `bm25`, `dense`, `hybrid`, `hybrid_rerank` on normalized text,
and `bm25`, `dense`, `hybrid` on raw text (raw-vs-normalized ablation). `--hashing` uses the
offline hashing embedder (tests only — not for reported numbers).
