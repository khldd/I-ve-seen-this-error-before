# Architecture

> Phases 1, 4, 5 and 6 are implemented. Sections for later phases are filled in as they land.

## Overview

```
            capture CLI (steb run / fix)             external corpora (SO, GitHub issues)
                        |                                         |
                        v                                         v
             ingest: parse -> redact -> normalize -> fingerprint -> dedup / content hash
                                          |
                                          v
        store: SQLite (records + metadata, source of truth) <-> BM25 index <-> vector index
                                          |
                                          v
        retrieval: exact fingerprint + BM25 + dense -> RRF fusion -> optional rerank
                                          |
                                          v
        MCP server (FastMCP, stdio)  <---  LangGraph agent
              ^                                 ^
     Claude Code / Desktop / VS Code    CLI `steb ask`, Streamlit web UI
```

## Agent graph (`src/steb/agent/graph.py`)

```
START -> parse_error -> exact_match_lookup
           exact hit -> generate_with_citations
           miss      -> hybrid_retrieve (memory + KB) -> grade_relevance
                          strong           -> generate_with_citations
                          weak, loops left -> rewrite_query -> hybrid_retrieve
                          weak, no loops   -> abstain
         generate_with_citations -> verify_citations
           verified          -> END
           nothing supported -> abstain -> END
```

## Components

### Capture (`src/steb/capture`)

`steb run -- <cmd>` starts the command from an argument list (`subprocess.Popen`, no shell).
stdout is inherited; stderr is teed to the terminal and to a capped buffer that keeps the tail
(where the exception is). On a non-zero exit with stderr output, the context is collected
(`context.py`): command, cwd, project (git repository name, else directory name), git branch /
commit / dirty flag, OS, Python version, a language guess from the command, and the versions of
the packages that appear in the stack trace. Versions are read from the `*.dist-info` folder next
to each `site-packages` frame (Node: `node_modules/<pkg>/package.json`); nothing is guessed.
When a command that failed before now succeeds, `steb run` suggests `steb fix <id> --commit HEAD`.
`steb fix` resolves the commit, stores its redacted diff (`git show`, capped), a note and a URL,
and marks the record resolved.

### Ingestion: redaction, parsing, normalization, fingerprinting (`src/steb/ingest`)

`pipeline.process()` = `redact -> parse -> normalize -> fingerprint -> content hash`.

- **Redaction** (`redact.py`): ordered regex rules for private keys, JWTs, AWS / GitHub / Slack /
  OpenAI / Anthropic / Google keys, bearer tokens, URL credentials, secret-named assignments,
  emails and home-directory user names, plus the local login name. Idempotent.
- **Parsing** (`parse.py`): Python tracebacks (chained exceptions keep the final one and record
  the chain; `SyntaxError` blocks), pytest short tracebacks, Node.js stacks (reordered outermost
  first), and a generic fallback (`XxxError: ...`, `error[E..]:`, `panic:`). Frames are classified
  as user or library frames (site-packages, stdlib, `<frozen>`, node_modules, `node:`).
- **Normalization** (`normalize.py`): absolute paths -> file name (or the path inside
  site-packages / node_modules), line numbers, addresses, UUIDs, timestamps, temp names, long
  numbers and hashes -> placeholders. `message_template()` also replaces numbers and quoted
  values but keeps quoted identifiers.
- **Fingerprint** (`fingerprint.py`): SHA-256 (16 hex) of language, exception type, message
  template and the innermost library frame. User frames are excluded (see
  [decisions](decisions.md)).

### Store and index sync (`src/steb/store`)

SQLite, schema versioned with `PRAGMA user_version`:

| Table | Content |
|---|---|
| `records` | one row per distinct error per `(source, project, dedup_key)`: redacted raw text, normalized text, exception type, message + template, language, main library, package versions, OS, status, occurrence count, first/last seen, content hash, and for KB documents title / URL / solution / external id / tags; `created_at`, `updated_at` |
| `occurrences` | every hit: timestamp, command, cwd, branch, commit, exit code |
| `fixes` | commit sha, redacted diff, note, URL |
| `records_fts` | FTS5 index (BM25) over exception type, title, library, solution, normalized and raw text; maintained by triggers |
| `embeddings` | one vector per record, model and text mode, with the record's `updated_at` at embedding time |

Update paths: a repeated error increments `occurrence_count` and appends an occurrence; linking
or removing a fix and re-ingesting a changed external document bump `updated_at` (strictly
increasing), which makes the dense index re-embed that record on the next sync; deletes cascade
to occurrences, fixes and embeddings, and the FTS triggers remove the row from the BM25 index.

### Retrieval (`src/steb/retrieval`)

`Retriever.search(error_text, mode, filters, packages)`:

1. The query goes through the same pipeline (`text.analyze_query`).
2. Metadata filters (language, library, project, source, status) select allowed record ids.
3. **exact**: records with the same fingerprint; **bm25**: FTS5 `bm25()` with column weights
   (exception type x3); **dense**: cosine similarity over the stored embeddings.
4. Reciprocal Rank Fusion (k = 60, exact weight 3: an exact match always ranks first).
5. `hybrid_rerank`: a cross-encoder rescores the top 20 (exact matches stay first).
6. Version awareness: hits whose recorded major version of a shared package differs from the
   caller's are annotated (`version_check: mismatch`) and demoted (x0.8).

Each hit has a `confidence` in [0, 1] (exact 1.0, else reranker probability, else cosine).
Text modes `normalized` / `raw` support the raw-vs-normalized ablation.

### Benchmarks (`src/steb/retrieval/benchmark.py`, `eval/`)

Dataset format: `corpus.jsonl` + `queries.jsonl` (documented in `benchmark.py` and
`eval/README.md`). The harness ingests the corpus through the real pipeline into an in-memory
store, runs each configuration (exact, bm25, dense, hybrid, hybrid_rerank; normalized and raw)
and writes `eval/results/retrieval_<dataset>_<timestamp>.json` with Recall@1/3/5/10, MRR, per
category, unanswerable-query confidence, latency, git commit and config.

### Agent (`src/steb/agent`)

See the graph above. Tools are reached through a backend: `InProcessBackend` (direct calls) or
`MCPBackend` (spawns `steb-mcp`, tools loaded with `langchain-mcp-adapters`). Grading compares
the best hit's confidence with `RELEVANCE_THRESHOLD`. The rewrite step asks the LLM for a
cleaner query (or uses the message template without an LLM) and drops the project filter.
Generation shows at most `AGENT_CONTEXT_HITS` sources and requires `[#id]` citations on every
sentence. Verification (`citations.py`) drops sentences that cite unknown ids or whose cited
source does not support them, repairs clearly supported uncited sentences, and abstains if
nothing survives. Providers: Anthropic (default), Ollama, OpenAI (optional), or none
(extractive answers; also the automatic fallback on any LLM error).

### MCP server and client (`src/steb/mcp_server`, `src/steb/mcp_client`)

FastMCP over stdio (`steb-mcp`). Tools: `search_past_errors`, `search_knowledge_base`,
`get_fix`, `record_error`, `link_fix`, `list_recent_errors`, `ask_steb`. The server warms up
(imports, model loading) before reading stdin. `python -m steb.mcp_client` is a demo client
using the official SDK: record an error, link a fix, then search a variant and ask the agent.

### External knowledge base (`src/steb/ingest/external.py`)

`steb ingest <file> --source stackoverflow|github` loads JSON / JSON Lines documents (id, title,
body, answer, url, tags, author, license). Each goes through the same pipeline as a captured
error (redact -> parse -> normalize -> fingerprint) and is stored as a record with
`source=stackoverflow`, keyed by `<source>:<id>`. Re-ingesting is incremental: unchanged
documents (same content hash) are skipped, changed ones are updated in place and re-embedded by
the next index sync, and `--prune` deletes documents that disappeared from the file. The answer
author and license are appended to the stored solution so citations keep the CC BY-SA
attribution. `eval/scripts/fetch_stackoverflow.py` builds such a file from the Stack Exchange
API.

### Web UI (`src/steb/web/app.py`)

Streamlit app over the same store and tool layer as the CLI and MCP server (one `StebTools`
instance per server process, models loaded once). Pages: Ask (agent answer, citations, trace and
verification report), Memory (filters on source / status / project / language, text filter,
timeline of occurrences, most frequent exception types, record details with fixes, diffs and
occurrences), Search (raw retrieval with per-retriever ranks and scores) and Benchmarks (tables
and charts read from `eval/results/`).

### Evaluation (`src/steb/zoo`, `eval/`, `finetune/`)

`steb.zoo` turns the bug zoo into a demo memory (`build_memory`, through the real `steb run`
code path), the frozen question set (`build_questions`: real errors from 5 variants per bug) and
benchmark datasets in the format of `steb.retrieval.benchmark`. `eval/scripts/run_generation.py`
runs the agent on every query against a store built from the dataset. `finetune/` prepares
triplets split by bug, trains the embedding model and compares it with the base model through
the same retrieval harness. Results: [report.md](report.md)._
