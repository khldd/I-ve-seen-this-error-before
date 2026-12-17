# Report material — results, analysis and limitations

Every number on this page is copied from a results file in `eval/results/` produced by a script
and logged with its git commit (named next to each table). Nothing is estimated.

Note: the first retrieval runs (in the git history) had a non-deterministic order between a
memory record and a Stack Overflow post sharing the same fingerprint, which moved the exact-match
row between runs. Fixed (own errors first, then by id) and re-run; only the exact row changed.

## Evaluation data

| Set | What | Size | Built by |
|---|---|---|---|
| Bug zoo | 30 small scripts that really crash (key/index, type/value, import, removed APIs, file/path, encoding, JSON, recursion, subprocess timeout, syntax...), each with a fixed version and a reference fix note. 24 go into the personal memory, 6 are held out. | 30 bugs | `eval/bug_zoo/` |
| Questions | Every bug re-run in 5 variants that change only superficial things: another machine's path, Windows paths, +37 lines, renamed functions, all combined. Real Python output, so ground truth is exact. | 150 (120 answerable, 30 unanswerable) | `eval/scripts/01-generate_questions.py` |
| `zoo` | Memory = the original error of the 24 in-memory bugs; queries = the 150 questions. | 24 docs / 150 queries | `eval/scripts/02-build_zoo_dataset.py` |
| `zoo_hard` | Same memory **plus 388 Stack Overflow Q&As as distractors**, and every question twice: full traceback and message-only (last line). | 412 docs / 300 queries (240 answerable) | same script + `eval/scripts/fetch_stackoverflow.py` |
| Stack Overflow KB | Top-voted Python questions with a traceback and an accepted answer for 20 exception types, via the Stack Exchange API, CC BY-SA (author, license and link kept). | 388 Q&A | `eval/scripts/fetch_stackoverflow.py` |

## Retrieval (R4) — Recall@k and MRR

File: `eval/results/retrieval_zoo_hard_20261217T170950Z.json` (commit `3adb70f`; the run's
dirty flag is set only because the `zoo` results file of the same batch was not committed yet).
A second independent run gave identical metrics.
240 answerable queries, 412 documents.

| Configuration | R@1 | R@3 | R@5 | R@10 | MRR | median latency (ms) |
|---|---|---|---|---|---|---|
| exact fingerprint | 0.450 | 0.450 | 0.450 | 0.450 | 0.450 | 0.5 |
| BM25 (normalized) | 0.825 | 0.917 | 0.958 | 1.000 | 0.884 | 1.7 |
| dense (normalized) | **0.917** | **0.979** | **1.000** | **1.000** | **0.950** | 14.9 |
| hybrid RRF (normalized) | 0.875 | 0.979 | 0.979 | 1.000 | 0.920 | 18.0 |
| hybrid + cross-encoder rerank | 0.896 | 0.979 | 1.000 | 1.000 | 0.932 | 1432.5 |
| BM25 (raw) | 0.825 | 0.917 | 0.958 | 1.000 | 0.884 | 1.9 |
| dense (raw) | 0.804 | 0.854 | 0.875 | 0.896 | 0.836 | 14.7 |
| hybrid RRF (raw) | 0.812 | 0.875 | 0.896 | 0.917 | 0.847 | 16.6 |

MRR split by query form (computed from the per-query runs in the same file):

| Configuration | full traceback | message-only |
|---|---|---|
| exact fingerprint | 0.900 | 0.000 |
| BM25 (normalized) | 0.992 | 0.776 |
| dense (normalized) | 1.000 | 0.899 |
| hybrid (normalized) | 1.000 | 0.840 |
| hybrid + rerank | 1.000 | 0.865 |
| dense (raw) | 0.992 | 0.681 |

On the small `zoo` set (24 documents, `retrieval_zoo_20261217T170119Z.json`) every method
except exact matching reaches R@1 = 1.000 (exact: 0.900), which is why we built `zoo_hard`.

**Findings.**

1. **Normalization matters for dense retrieval**: MRR 0.836 (raw) → 0.950 (normalized), and
   0.681 → 0.899 on message-only queries. Paths, user names and line numbers dominate the raw
   embedding. BM25 is insensitive to it (same 0.884) because its tokenizer already drops most of
   that noise.
2. **The fingerprint is a precise but narrow tool**: it finds the path / Windows / line-number
   variants (it is designed to; MRR 0.900 on full tracebacks), misses renamed functions (user frames are part of it, by design
   to avoid wrong merges) and can never match a message-only query (no frames). It is the fast
   first step of the agent, not a retriever.
3. **Dense beats BM25 and even the hybrid** on this set. RRF gives BM25's mistakes on short
   message-only queries the same weight as dense's correct answers. Reranking recovers part of the
   gap but costs ~100x latency on CPU.
4. Recall@10 is 1.000 for every non-exact method: the right record is always in the candidate set;
   the differences are about ranking.

## Generation (R4) — the LangGraph agent end to end

File: `eval/results/generation_zoo_hard_20261217T112707Z.json` (commit `126a9f8`, clean).
300 queries, agent in extractive mode (no LLM key on the evaluation machine), retrieval
`hybrid_rerank`, abstention threshold 0.65 on dense similarity, at most 2 corrective loops.

| Metric | Value |
|---|---|
| Answer rate on answerable queries | 0.979 |
| Abstention rate on unanswerable queries | 0.633 |
| Abstention accuracy (answer ↔ abstain correct) | 0.910 |
| Memory abstention accuracy (KB-only answer for a held-out bug counts as correct) | 0.963 |
| Unanswerable queries answered from Stack Overflow only | 0.267 |
| Citation precision (cited memory records that are the right one) | 0.977 |
| Citation recall (right record cited) | 0.917 |
| Fix correctness (reference fix reproduced, token F1 ≥ 0.6) | 0.917 |
| Mean fix F1 | 0.928 |
| Groundedness (sentences kept by the citation verifier) | 1.000 |
| Median latency | 2.75 s |

The LLM-generated variant (`--llm --judge`, LLM-as-judge with the rubric in
`eval/scripts/run_generation.py`) needs an API key; it is not in the results yet.

## Fine-tuning (R7) — base vs fine-tuned embeddings

File: `eval/results/finetune_20261217T113203Z.json` (commit `a3582d6`, clean). Base
`all-MiniLM-L6-v2`; fine-tuned for 3 epochs on 423 triplets (120 from the train half of the bug
zoo, 303 from Stack Overflow), MultipleNegativesRankingLoss with mined hard negatives, CPU,
1016 s. Test: 120 answerable queries about the 12 **test** bugs (never seen in training) + 60
unanswerable, against the 412-document `zoo_hard` corpus.

| Model | Config | R@1 | MRR | mean top confidence, unanswerable | mean top confidence, answerable |
|---|---|---|---|---|---|
| base | dense (normalized) | 0.917 | 0.948 | 0.588 | 0.918 |
| fine-tuned | dense (normalized) | 0.917 | 0.948 | **0.497** | 0.917 |
| base | hybrid (normalized) | 0.875 | 0.917 | 0.549 | 0.931 |
| fine-tuned | hybrid (normalized) | 0.800 | 0.881 | 0.450 | 0.927 |
| base | dense (raw) | 0.817 | 0.846 | 0.580 | 0.859 |
| fine-tuned | dense (raw) | 0.808 | 0.838 | 0.481 | 0.876 |

**Findings.** Fine-tuning does **not** improve ranking (dense MRR unchanged at 0.948, hybrid
worse). It does widen the gap between known and unknown errors: the best hit of an unanswerable
query drops from 0.59 to 0.50 similarity while answerable queries keep ~0.92, which is exactly
the signal the agent uses to abstain. With 423 triplets this is a small experiment; the ranking
ceiling on this test set is already high (R@5 = 1.000 for the base model).

## Limitations

- **The bug zoo is synthetic.** Variants are realistic Python output, but the memory has 24 bugs;
  a real developer's memory would be larger and noisier. `zoo_hard` adds 388 real distractors to
  partially address this.
- **Stack Overflow posts are scored as non-relevant** in `zoo_hard` even when one happens to
  describe the same error type, so retrieval numbers there are slightly pessimistic.
- **The abstention threshold (0.65) was chosen on `zoo_hard` itself**
  (see `docs/decisions.md`), so abstention numbers are optimistic. Held-out bugs that share an
  exception type and message shape with a memory bug (`KeyError: 'X'` vs `KeyError: 'Y'`) are the
  main remaining false answers.
- **No LLM in the reported generation run.** The extractive agent quotes the stored fix, which
  makes fix correctness and groundedness easy to achieve; an LLM run will be lower on
  groundedness and needs the judge plus a hand-checked sample (the results file lists one).
- **The cross-encoder** (`ms-marco-MiniLM-L-6-v2`) is trained on web search, not tracebacks: its
  probabilities saturate near 1.0 for any traceback pair. It is used for ranking only.
- **Python only** in the evaluation; parsing supports Node and pytest output but they are not
  benchmarked. Measured on a laptop CPU (no GPU), which drives the reranker latency.
- **Version awareness** (package versions in metadata, version-compatibility scoring) is
  implemented but not stressed by the bug zoo, which runs everything with one Python version.

## Reproducing everything

```powershell
uv sync
uv run python eval/scripts/fetch_stackoverflow.py
uv run python eval/scripts/02-build_zoo_dataset.py
uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/zoo
uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/zoo_hard
uv run python eval/scripts/run_generation.py
uv run --group finetune python finetune/prepare.py
uv run --group finetune python finetune/train.py
uv run python finetune/compare.py
```

Step 1 of the question set (`01-generate_questions.py`) is already frozen in
`eval/datasets/questions.jsonl`; re-running it regenerates the questions with the local Python.
