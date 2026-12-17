# eval/

Benchmarks for steb (requirement R4).

- `bug_zoo/` — 30 small scripts (`cases/<id>/buggy.py` + `fixed.py`) that trigger real errors,
  described in `catalog.json` (category, exception, reference fix note, identifiers to rename,
  whether the bug goes into the memory). 24 are in the memory, 6 are held out.
- `datasets/` — frozen evaluation datasets. Tracked in git.
  - `questions.jsonl` — 150 questions: every bug re-run in 5 variants (other path, Windows
    paths, shifted lines, renamed functions, all combined); 120 answerable, 30 unanswerable.
  - `zoo/` — benchmark format: memory = original errors of the 24 bugs, queries = the 150.
  - `zoo_hard/` — same + 388 Stack Overflow distractors + message-only copies (300 queries). The
    corpus is rebuilt locally (Stack Overflow text is not committed; ids in
    `stackoverflow_ids.txt`).
  - `zoo_ft_test/` — queries of the fine-tuning test split (corpus rebuilt locally).
  - `smoke/` — 12 documents / 16 queries, hand-written, **only** to test the harness
    (`tests/test_benchmark.py`). Never report its numbers.
- `scripts/` — benchmark runners:
  - `01-generate_questions.py` — runs the zoo in every variant -> `questions.jsonl`;
  - `02-build_zoo_dataset.py` — builds `zoo/` and `zoo_hard/`;
  - `03-build_memory.py` — fills your real steb memory with the zoo (demo);
  - `fetch_stackoverflow.py` — downloads the Stack Overflow knowledge base;
  - `run_retrieval.py` — retrieval benchmark (Recall@k, MRR, ablations);
  - `run_generation.py` — generation benchmark (abstention, citation precision / recall, fix
    correctness, groundedness, latency; optional LLM-as-judge);
  - `make_smoke_dataset.py` — regenerates `datasets/smoke/`.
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
