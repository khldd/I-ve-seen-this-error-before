# Design decisions

Log of notable design decisions. These feed the technical report.
Format: date, decision, alternatives considered, why.

---

### 2026-10-18 — uv + `pyproject.toml`, pinned to Python 3.12

- **Decision**: manage the environment and dependencies with uv; `requires-python >= 3.11`, local
  development pinned to 3.12 via `.python-version`.
- **Alternatives**: pip + `requirements.txt`; Poetry; the newest Python (3.14).
- **Why**: uv gives a reproducible lockfile and fast installs on all three OSes. 3.12 is chosen over
  the newest release because ML dependencies (PyTorch, sentence-transformers, vector stores) tend
  to publish wheels for new Python versions late.

### 2026-10-18 — Dependencies added per phase

- **Decision**: `pyproject.toml` starts with only dev tools (pytest, ruff); runtime dependencies are
  added in the phase that first uses them.
- **Alternatives**: declare the whole stack up front.
- **Why**: keeps each phase's commit self-contained and makes the history show when and why each
  library was introduced.

### 2026-10-18 — API LLM provider by default, Ollama supported

- **Decision**: the LLM provider is configurable via `.env`; the team will use an API provider by
  default (exact provider TBD). Local Ollama remains a supported option.
- **Alternatives**: local-only (Ollama) by default.
- **Why**: better answer and judge quality on the team's Windows machines without a local GPU
  requirement. Error logs can be sensitive, so redaction runs before anything is stored or sent,
  and users can switch to Ollama to keep everything local.

### 2026-10-18 — Docstrings enforced by the linter

- **Decision**: ruff's pydocstyle rules (`D`, Google convention) are enabled for `src/`.
- **Alternatives**: rely on review only.
- **Why**: documented code is graded; enforcing it in CI/lint avoids gaps.

### 2026-11-24 — Redaction runs first; derived fields only ever see redacted text

- **Decision**: the ingestion pipeline is `redact -> parse -> normalize -> fingerprint`. Rules
  cover private keys, JWTs, provider tokens (AWS, GitHub, Slack, OpenAI, Anthropic, Google),
  bearer tokens, URL credentials, `password=`-style assignments, emails, home-directory user
  names, plus the local login name. Placeholders keep the text readable (`<REDACTED:jwt>`).
  The one exception: package versions are looked up from the *unredacted* frame paths at
  capture time, and only the resulting `{package: version}` map is stored.
- **Alternatives**: redact at display time; redact after normalization.
- **Why**: a secret that reaches the database, the embedding model or the LLM provider can't be
  taken back. Redacting first means no derived field (template, fingerprint, FTS index,
  embedding) can leak it.

### 2026-11-24 — Fingerprint = language + exception type + message template + innermost library frame

- **Decision**: user frames (file names, functions, line numbers in your own code) are left out.
  In message templates, numbers and quoted *values* become `<NUM>` / `<STR>`, but quoted
  *identifiers* (`'DataFrame'`, `'append'`, `'pandas'`) are kept.
- **Alternatives**: hash the whole normalized trace (Sentry-style with user frames); replace all
  quoted literals.
- **Why**: user frames change with every refactor and split one recurring bug into many
  records. Replacing every literal would merge `'list' object has no attribute 'foo'` with
  `'DataFrame' object has no attribute 'append'`, which are different bugs. The library frame
  pins down where inside a library the error surfaced, which also makes the fingerprint
  version-sensitive. Variants that change identifiers (e.g. a different missing key) get a
  different fingerprint and must be found by BM25 / dense retrieval instead — the retrieval
  benchmark measures exactly that.

### 2026-11-24 — Deduplicate per project; occurrences in their own table

- **Decision**: records are unique per `(source, project, dedup_key)`; for captured errors the
  dedup key is the fingerprint, for external documents their external id. Every hit is stored in
  `occurrences` (timestamp, command, cwd, branch, commit, exit code).
- **Alternatives**: one global record per fingerprint; no occurrence history.
- **Why**: fixes and versions are usually project-specific, and exact fingerprint lookup still
  finds the record from another project. Two Stack Overflow questions can share a fingerprint
  but are different documents. The occurrence table feeds the timeline and "seen N times".

### 2026-11-24 — No shell in the capture runner

- **Decision**: `steb run -- <cmd>` starts the command from an argument list with `Popen`;
  stdout is inherited, stderr is teed to the terminal and a capped buffer (the tail is kept).
- **Alternatives**: `shell=True`; capturing via a PTY.
- **Why**: identical behaviour on Windows/macOS/Linux and no quoting/injection issues. Shell
  builtins need an explicit `cmd /c` / `sh -c`, which the error message explains.

### 2026-11-24 — BM25 with SQLite FTS5, embeddings in SQLite with exact NumPy search

- **Decision**: the BM25 index is an FTS5 external-content table over `records`, kept in sync by
  triggers. Embeddings are stored in an `embeddings` table (record, model, text mode,
  `updated_at`) and searched by brute-force cosine similarity; `DenseIndex.sync()` re-embeds
  rows whose `updated_at` changed, deletes cascade. `qdrant-client` was briefly added and then
  removed.
- **Alternatives**: rank-bm25 in memory; Chroma or Qdrant local mode.
- **Why**: one SQLite file is the single source of truth, so inserts, fix linking (which must
  re-index a record) and deletes keep all three views consistent transactionally (R6). Qdrant's
  and Chroma's local modes lock their storage to one process, but the CLI, the MCP server and
  the web UI open the memory concurrently. For a personal memory plus a knowledge base of tens
  of thousands of documents, exact search is fast (milliseconds) and has no recall loss from
  approximate indexes. The `Embedder` interface keeps the model swappable (fine-tuned model,
  Phase 8). `updated_at` is strictly increasing per record so two quick writes in the same
  clock tick can't hide a change from the sync.

### 2026-11-24 — Exact match pinned first; RRF over exact, BM25 and dense; reranker optional

- **Decision**: Reciprocal Rank Fusion (k = 60) with weight 3 for the exact-fingerprint ranking,
  so an exact match always ranks first; optional cross-encoder reranking of the top 20
  (`cross-encoder/ms-marco-MiniLM-L-6-v2`); default embedder `all-MiniLM-L6-v2`. Hits recorded
  with an incompatible major version of a shared package are annotated and demoted (x0.8).
- **Alternatives**: weighted score fusion; always rerank.
- **Why**: RRF needs no score calibration between BM25 and cosine. Each hit exposes a
  `confidence` (1.0 for exact, reranker probability, else cosine) used by the agent to decide
  whether retrieval was strong. Reranking costs latency, so it is a separate mode and the
  benchmark measures its value.

### 2026-11-24 — The agent: deterministic grading, bounded rewrites, sentence-level citation checks

- **Decision**: LangGraph `StateGraph` with nodes parse -> exact match -> hybrid retrieve ->
  grade -> (rewrite, max `AGENT_MAX_CORRECTIVE_LOOPS`) -> generate -> verify -> answer |
  abstain. Relevance grading uses the hit confidence, not an LLM. Answers cite `[#id]`;
  verification drops sentences with invalid ids or unsupported claims (lexical support, plus an
  optional LLM judge), repairs clearly supported uncited sentences, and abstains when nothing
  survives. Without an LLM (no key, `LLM_PROVIDER=fake`, provider error) the agent writes an
  extractive answer from the records.
- **Alternatives**: LLM grader (CRAG-style); trust the model's citations.
- **Why**: thresholded confidence is cheap, deterministic and measurable in the benchmark.
  Citation checks catch hallucinated ids and claims, which are the main risk of a "you fixed
  this before" tool. The extractive fallback makes the demo and the tests independent of API
  keys.

### 2026-11-24 — One tool implementation, two transports

- **Decision**: `steb.mcp_server.tools.StebTools` implements the tools; the FastMCP server
  exposes them over stdio, and the agent calls them either in-process (default, fast) or
  through the MCP server (`steb ask --via-mcp`, via `langchain-mcp-adapters`).
- **Alternatives**: separate code paths for the agent and for MCP clients.
- **Why**: a coding agent and the steb agent see identical results, and R2/R3 are exercised by
  the same code. The server imports its heavy dependencies and loads the models *before* it
  starts reading stdin: on Windows, loading scipy/torch DLLs for the first time while the stdio
  reader thread is blocked on stdin deadlocked the process.

### 2026-11-24 — Dependencies added for phases 1, 4, 5 and 6

- `typer`, `pydantic-settings` (CLI, settings), `sentence-transformers` (embeddings,
  cross-encoder; brings PyTorch), `langgraph` + `langchain-core`, `langchain-anthropic` and
  `langchain-ollama` (agent, LLM providers), `mcp` + `langchain-mcp-adapters` (MCP server and
  client). `langchain-openai` is optional and not installed. On Linux, `uv sync` installs the
  CUDA build of PyTorch by default; a CPU-only index can be configured if that is too large.

### 2026-12-17 — One Phase 1 implementation: merging two parallel versions

- **Decision**: Phase 1 was implemented twice in parallel: once on `main` (`store/database.py`,
  `commands.py`, `capture/git.py`, merged 2026-11-10) and once locally as the base of the
  retrieval, agent and MCP work (`store/sqlite.py`, `ingest/pipeline.py`, `capture/service.py`).
  When merging, we kept the second one and removed the first; the design decisions recorded above
  for the first version (redaction inside the store, labelled placeholders, path normalization,
  precision-first fingerprints, `user_version` schema versioning, live streaming capture) all
  carry over to the kept version.
- **Alternatives**: port phases 4-6 onto the `main` version; keep both stores.
- **Why**: the retrieval indexes (FTS5, embeddings), the agent and the MCP tools already depend on
  the kept store; two stores would mean two sources of truth.

### 2026-12-17 — Abstention uses dense cosine, threshold 0.65

- **Decision**: `Hit.confidence` (the agent's answer/abstain signal) is 1.0 for an exact
  fingerprint match, else the dense cosine similarity; the cross-encoder probability is only a
  fallback. `RELEVANCE_THRESHOLD` defaults to 0.65.
- **Evidence**: `eval/results/retrieval_zoo_hard_20261217T110512Z.json`, in the git history at
  commit `c8f5d79` (it was produced before this change, so its `top_confidence` is the reranker
  probability for `hybrid_rerank`; later results files report the new dense-based confidence).
  Its dense confidences are identical to the re-run `retrieval_zoo_hard_20261217T170950Z.json`. With
  `hybrid_rerank`, the MS MARCO cross-encoder scores the best hit of *unanswerable* queries at
  0.98-1.00, the same as answerable ones, so no threshold can separate them. Dense cosine does:
  answerable full tracebacks score >= 0.88, message-only ones >= 0.63, while unanswerable
  message-only queries stay <= 0.52. A sweep over thresholds on the same file gave the best
  accuracy at 0.65 (answers 97.9 % of answerable queries, abstains on 80 % of unanswerable ones).
- **Alternatives**: keep the reranker probability with a high threshold; an LLM relevance grader.
- **Limitation**: the threshold was chosen on the evaluation set itself, so the abstention
  numbers of the generation benchmark are optimistic; a held-out calibration set is future work.

### 2026-12-17 — MCP server keeps loading its models before the handshake

- **Decision**: `steb-mcp` still warms up (imports, embedding and reranker models) before
  serving; clients that time out (Claude Code's default is 30 s) are started with a longer
  timeout (`MCP_TIMEOUT=120000`), documented in `docs/mcp.md`.
- **Alternative tried**: answer the handshake immediately and warm up in a background thread,
  with tool calls waiting for it. On Windows the first tool call hung in 3 of 3 runs: loading the
  PyTorch DLLs while the stdio reader thread is blocked on stdin deadlocks, the same problem
  recorded on 2026-11-24.
- **Why**: a slower first connection is better than a server that hangs during the demo.
