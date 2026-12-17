# steb — seen this error before

**A personal error memory for developers.** steb captures every error you hit and how you
fixed it. When an error shows up again, it answers *"last time you fixed this by ..."*, citing
your past commit, your note, or a Stack Overflow / GitHub source. Coding agents (Claude Code,
Claude Desktop, VS Code) can query it via MCP.

> Status: capture, store, retrieval, the LangGraph agent and the MCP server work (phases 1, 4,
> 5, 6). Bug zoo, external knowledge base, benchmarks on real data, fine-tuning and the web UI
> are in progress. The idea in detail: [docs/pitch.md](docs/pitch.md).

## How it works

1. **Capture** — `steb run -- <command>` runs any command. On failure it stores the redacted
   stack trace plus context (command, cwd, project, git branch/commit, language, package versions,
   OS, timestamp). Repeats of the same error are deduplicated by a stable fingerprint.
2. **Fix linking** — `steb fix <id>` attaches the fix (commit sha + diff, a note, a URL) and
   re-indexes the record as resolved.
3. **Knowledge base** — an external corpus of Stack Overflow Q&A and GitHub issues with fix PRs
   covers errors you've never seen.
4. **Ask** — paste or pipe an error; a LangGraph agent retrieves similar past errors and external
   solutions (exact fingerprint + BM25 + dense, fused with RRF, optional reranking) and answers
   with verified citations, or abstains honestly.
5. **Use from anywhere** — an MCP server exposes the memory to coding agents.

## Course requirements

| Req | Description | Where | Status |
|---|---|---|---|
| R1 | Document management: RAG, metadata, citations, docs | `src/steb/ingest`, `src/steb/store`, `src/steb/agent/citations.py`, `docs/` | in progress |
| R2 | Tool calling / MCP server (≥ 2 tools) + client | `src/steb/mcp_server` (7 tools), `src/steb/mcp_client` | done |
| R3 | LangChain / LangGraph | `src/steb/agent` (`StateGraph`, tools via `langchain-mcp-adapters`) | done |
| R4 | Benchmarking: retrieval (Recall@k, MRR) + generation, ≥ 50 questions | `src/steb/retrieval/benchmark.py`, `eval/` | in progress (harness ready, datasets pending) |
| R5 | Web interface | `src/steb/web` (Streamlit) | todo |
| R6 | Ingestion pipeline with metadata and updates | `src/steb/ingest`, `src/steb/store` | in progress (captured errors done, external KB pending) |
| R7 | Fine-tuning experiment vs baseline | `finetune/` | todo |

## Setup

Requires [uv](https://docs.astral.sh/uv/). On Windows:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then, from the repo root:

```bash
uv sync              # creates .venv with Python 3.12 and all dependencies
cp .env.example .env # then set ANTHROPIC_API_KEY (or LLM_PROVIDER=ollama / fake)
uv run pytest
uv run ruff check .
```

The first search downloads the embedding model (`all-MiniLM-L6-v2`) and the reranker
(`ms-marco-MiniLM-L-6-v2`) from Hugging Face (~180 MB). Without an LLM key, `steb ask` still
works: it writes an extractive answer from your records.

## Usage

```bash
# capture: run any command through steb
uv run steb run -- python app.py
#   steb: recorded new error #3: KeyError: 'database_url'

# link the fix once you've fixed it
uv run steb fix 3 --commit HEAD --note "read DATABASE_URL from the environment"

# next time (any project):
#   steb: seen this error before: #3, 2 times (first 2026-11-02)
#   steb: last time you fixed it on 2026-11-02, commit 1a2b3c4d5e, note: "..."

# ask for a cited answer (pipe or paste an error)
python app.py 2>&1 | uv run steb ask -
uv run steb ask -v "KeyError: 'database_url'"        # -v shows the agent's steps
uv run steb ask --via-mcp "KeyError: 'database_url'" # tools called through the MCP server

# browse
uv run steb list --status unresolved
uv run steb show 3
uv run steb search "KeyError: 'database_url'" --mode hybrid_rerank
uv run steb rm 3
```

Data lives in `STEB_HOME` (default `~/.steb`): one SQLite database with the records, the BM25
index and the embeddings.

### MCP (Claude Code, Claude Desktop, VS Code)

```bash
claude mcp add steb -- uv run --directory /path/to/this/repo steb-mcp
```

Tools: `search_past_errors`, `search_knowledge_base`, `get_fix`, `record_error`, `link_fix`,
`list_recent_errors`, `ask_steb`. See [docs/mcp.md](docs/mcp.md) for other clients and
`uv run python -m steb.mcp_client` for a scripted demo.

### Benchmarks

```bash
uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/<name>
```

writes `eval/results/retrieval_<name>_<timestamp>.json` (Recall@1/3/5/10, MRR, per category,
latency, git commit, config). See [eval/README.md](eval/README.md) for the dataset format.

## Repository layout

```
src/steb/      capture, ingest, store, retrieval, agent, mcp_server, mcp_client, web, cli, config
eval/          bug_zoo, datasets, scripts, results
finetune/      embedding fine-tuning experiment
data/          local data (gitignored, populated by scripts)
docs/          architecture, decisions, data sources, pitch, MCP setup, team tasks
tests/
```

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 0 | Scaffolding, tooling, pitch | done |
| 1 | Capture CLI, SQLite store, normalization, fingerprinting, secret redaction | done |
| 2 | Bug zoo + personal memory + eval dataset v1 | todo |
| 3 | External KB ingestion with dedup and incremental updates | todo |
| 4 | Hybrid retrieval (exact, BM25, dense, RRF, rerank) + retrieval benchmark | done (harness; results need the Phase 2 dataset) |
| 5 | LangGraph agent with corrective loop, cited generation, citation verification | done |
| 6 | MCP server + demo client | done |
| 7 | Generation benchmark | todo |
| 8 | Embedding fine-tuning, base vs fine-tuned | todo |
| 9 | Streamlit web UI | todo |
| 10 | Hardening, report, demo | todo |

## Team

| Member | Focus |
|---|---|
| Khaled | Capture & store, normalization/fingerprinting/redaction, retrieval, LangGraph agent, MCP |
| Haider | Bug zoo & eval datasets, external KB ingestion, generation benchmark, fine-tuning, web UI |
| Ikram Ferchichi | Evaluation: bug zoo, questions and qrels, external KB ingestion prototype; supporting tasks ([docs/team-tasks.md](docs/team-tasks.md)) |
| Malak Ghannouchi | Supporting tasks: cross-platform testing, demo script, report figures ([docs/team-tasks.md](docs/team-tasks.md)) |

## Documentation

- [docs/pitch.md](docs/pitch.md) — the idea and why it matters
- [docs/architecture.md](docs/architecture.md) — system design
- [docs/decisions.md](docs/decisions.md) — design decision log
- [docs/data.md](docs/data.md) — data sources and licenses
- [docs/mcp.md](docs/mcp.md) — connecting MCP clients
- [docs/team-tasks.md](docs/team-tasks.md) — open tasks per team member
