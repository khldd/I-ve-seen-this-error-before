# steb — seen this error before

**A personal error memory for developers.** steb captures every error you hit and how you
fixed it. When an error shows up again, it answers *"last time you fixed this by ..."*, citing
your past commit, your note, or a Stack Overflow / GitHub source. Coding agents (Claude Code,
Claude Desktop, VS Code) can query it via MCP.

> Status: **Phase 2 complete — bug zoo, memory and evaluation dataset v1** on top of the Phase 1
> personal memory (capture, secret redaction, normalization, fingerprinting, SQLite store,
> `steb` command line). Phase 3 (external knowledge base ingestion) is next. See the roadmap below.
> The idea in detail: [docs/pitch.md](docs/pitch.md).

## How it works

1. **Capture** — `steb run -- <command>` runs any command. On failure it stores the redacted
   stack trace plus context (command, cwd, project, git branch/commit, language, package versions,
   OS, timestamp). *(Phase 1 stores command, git branch/commit, language and timestamp; the
   other fields are planned.)*
2. **Fix linking** — `steb fix <id>` attaches the fix (commit sha / diff, a note, a URL) and
   re-indexes the record as resolved. *(Phase 1 stores a commit sha and a note; diff, URL and
   re-indexing come later.)*
3. **Knowledge base** — an external corpus of Stack Overflow Q&A and GitHub issues with fix PRs
   covers errors you've never seen.
4. **Ask** — paste or pipe an error; a LangGraph agent retrieves similar past errors and external
   solutions and answers with verified citations, or abstains honestly.
5. **Use from anywhere** — an MCP server exposes the memory to coding agents.

## Course requirements

| Req | Description | Where | Status |
|---|---|---|---|
| R1 | Document management: RAG, metadata, citations, docs | `src/steb/ingest`, `src/steb/store`, `docs/` | in progress (store, metadata, docs done; RAG and citations todo) |
| R2 | Tool calling / MCP server (≥ 2 tools) + client | `src/steb/mcp_server`, `src/steb/mcp_client` | todo |
| R3 | LangChain / LangGraph | `src/steb/agent` | todo |
| R4 | Benchmarking: retrieval (Recall@k, MRR) + generation, ≥ 50 questions | `eval/`, `src/steb/zoo` | in progress (150 questions, qrels, exact-match baselines done; hybrid retrieval and generation todo) |
| R5 | Web interface | `src/steb/web` (Streamlit) | todo |
| R6 | Ingestion pipeline with metadata and updates | `src/steb/ingest`, `src/steb/store` | in progress (personal errors done; external KB and updates todo) |
| R7 | Fine-tuning experiment vs baseline | `finetune/` | todo |

## Setup

Requires [uv](https://docs.astral.sh/uv/). On Windows:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then, from the repo root:

```bash
uv sync              # creates .venv with Python 3.12 and dev tools
cp .env.example .env # then fill in your LLM provider and keys
uv run pytest        # run the test suite
uv run ruff check .
```

## Usage (Phase 1)

Run these from the repo root (the database is created at `./data/steb.db`, relative to the folder
you run steb from):

```bash
uv run steb run -- pytest -x          # run any command; if it fails, the error is recorded
uv run steb list                      # recent errors: id, count, fixed?, last seen
uv run steb show 1                    # everything about error #1
uv run steb fix 1 --note "pinned urllib3" --commit a1b2c3d
```

The second time the same error happens, `steb run` says so and shows your last fix:

```
steb: seen this error before! #1 (KeyError: 'name'), now 2 times.
steb: last fix: added a default value (commit a1b2c3d)
```

steb's own messages go to stderr, the wrapped command's output to stdout, and the command's exit
code is passed through unchanged. Everything is redacted (API keys, passwords, emails, your
username in paths) before it is stored.

## Evaluation (Phase 2)

The benchmark follows the course labs (`labs/05-Evaluation`): `questions.jsonl`, `qrels.json`,
then precision / recall at K. It is built from the **bug zoo** (`eval/bug_zoo`): 30 small Python
scripts that crash on purpose, each with a fix. 24 of them go into the personal memory (run with
`steb run`, fixed with `steb fix`); 6 are held out and give the *unanswerable* questions. Every
bug is run again in 5 variants (other folder, Windows paths, other line numbers, renamed
functions, everything at once), which gives **150 questions** (120 answerable, 30 unanswerable)
with exact ground truth.

```bash
uv run python eval/scripts/01-generate_questions.py   # run the zoo -> eval/datasets/questions.jsonl
uv run python eval/scripts/02-building_qrels.py       # build the memory + eval/datasets/qrels.json
uv run python eval/scripts/03-benchmarking_retrieval.py   # -> eval/results/baseline_exact_match.json
```

First results (recall@1 of exact matching, from `eval/results/baseline_exact_match.json`):

| Strategy | path | windows | lines | rename | combo | overall |
|---|---|---|---|---|---|---|
| raw text | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| normalized text | 0.96 | 0.96 | 0.96 | 0.17 | 0.00 | 0.61 |
| fingerprint | 1.00 | 1.00 | 1.00 | 0.17 | 0.04 | 0.64 |

Exact matching solves "same bug, other machine / other line" and fails when code was renamed.
That gap is what hybrid retrieval (Phase 4) must close.

Usage instructions for the MCP server and web app will be added as each feature lands.

## Repository layout

```
src/steb/      capture, ingest, store, zoo, retrieval, agent, mcp_server, mcp_client, web, cli, config
eval/          bug_zoo, datasets, scripts, results
finetune/      embedding fine-tuning experiment
data/          local data (gitignored, populated by scripts)
docs/          architecture, decisions, data sources, pitch, report drafts
tests/
```

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 0 | Scaffolding, tooling, pitch | done |
| 1 | Capture CLI, SQLite store, normalization, fingerprinting, secret redaction | done |
| 2 | Bug zoo + personal memory + eval dataset v1 | done |
| 3 | External KB ingestion with dedup and incremental updates | next |
| 4 | Hybrid retrieval (exact, BM25, dense, RRF, rerank) + retrieval benchmark | todo |
| 5 | LangGraph agent with corrective loop, cited generation, citation verification | todo |
| 6 | MCP server + demo client | todo |
| 7 | Generation benchmark | todo |
| 8 | Embedding fine-tuning, base vs fine-tuned | todo |
| 9 | Streamlit web UI | todo |
| 10 | Hardening, report, demo | todo |

## Team

| Member | Focus |
|---|---|
| Khaled | Capture & store, normalization/fingerprinting/redaction, retrieval, LangGraph agent, MCP |
| Haider | Bug zoo & eval datasets, external KB ingestion, generation benchmark, fine-tuning, web UI |
| Malak Ghannouchi | MCP server and demo client, web UI (with Haider), report and documentation |
| Ikram Ferchichi | Evaluation: questions, qrels, retrieval and generation benchmarks (with Haider) |

## Documentation

- [docs/pitch.md](docs/pitch.md) — the idea and why it matters
- [docs/architecture.md](docs/architecture.md) — system design
- [docs/decisions.md](docs/decisions.md) — design decision log
- [docs/data.md](docs/data.md) — data sources and licenses
