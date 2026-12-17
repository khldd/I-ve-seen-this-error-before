# steb — seen this error before

**A personal error memory for developers.** steb captures every error you hit and how you
fixed it. When an error shows up again, it answers *"last time you fixed this by ..."*, citing
your past commit, your note, or a Stack Overflow / GitHub source. Coding agents (Claude Code,
Claude Desktop, VS Code) can query it via MCP.

> Status: **all phases implemented** — capture, store, Stack Overflow knowledge base, hybrid
> retrieval, LangGraph agent, MCP server, Streamlit UI, retrieval / generation benchmarks and the
> fine-tuning experiment. Results and limitations: [docs/report.md](docs/report.md). Live demo:
> [docs/demo.md](docs/demo.md). The idea in detail: [docs/pitch.md](docs/pitch.md).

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
| R1 | Document management: RAG, metadata, citations, docs | `src/steb/ingest`, `src/steb/store`, `src/steb/agent/citations.py`, `docs/` | done |
| R2 | Tool calling / MCP server (≥ 2 tools) + client | `src/steb/mcp_server` (7 tools), `src/steb/mcp_client`, `.mcp.json` | done |
| R3 | LangChain / LangGraph | `src/steb/agent` (`StateGraph`, tools via `langchain-mcp-adapters`) | done |
| R4 | Benchmarking: retrieval (Recall@k, MRR) + generation, ≥ 50 questions | `eval/` (150 questions, 300 in the hard set), `eval/results/` | done |
| R5 | Web interface | `src/steb/web/app.py` (Streamlit) | done |
| R6 | Ingestion pipeline with metadata and updates | `src/steb/ingest` (`steb run`, `steb ingest` with updates and `--prune`), `src/steb/store` | done |
| R7 | Fine-tuning experiment vs baseline | `finetune/`, `eval/results/finetune_*.json` | done |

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

The repo has a `.mcp.json`: start Claude Code in this folder with `MCP_TIMEOUT=120000 claude`
(PowerShell: `$env:MCP_TIMEOUT = "120000"; claude`), because the server loads its models before
answering (~20 s). From elsewhere:

```bash
claude mcp add steb -- uv run --directory /path/to/this/repo steb-mcp
```

Tools: `search_past_errors`, `search_knowledge_base`, `get_fix`, `record_error`, `link_fix`,
`list_recent_errors`, `ask_steb`. See [docs/mcp.md](docs/mcp.md) for other clients and
`uv run python -m steb.mcp_client` for a scripted demo.

### Knowledge base (Stack Overflow)

```bash
uv run python eval/scripts/fetch_stackoverflow.py                      # ~400 Q&As, CC BY-SA
uv run steb ingest data/raw/stackoverflow.jsonl --source stackoverflow  # re-run: only changes
uv run steb ingest data/raw/stackoverflow.jsonl --source stackoverflow --prune  # + delete removed
```

### Demo memory (bug zoo)

```bash
uv run python eval/scripts/03-build_memory.py   # 24 real errors + their fixes, as if you hit them
uv run steb run -- python eval/bug_zoo/cases/key_error_config/buggy.py   # "seen this error before"
```

### Web UI

```bash
uv run streamlit run src/steb/web/app.py
```

Pages: **Ask** (cited answer + agent trace), **Memory** (filters, timeline, record details),
**Search** (raw retrieval scores), **Benchmarks** (results files).

### Benchmarks

```bash
uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/zoo_hard   # Recall@k, MRR
uv run python eval/scripts/run_generation.py                                   # agent end to end
uv run python finetune/compare.py                                              # base vs fine-tuned
```

Each writes a results file to `eval/results/` with the git commit and the configuration. Headline
results (from those files, see [docs/report.md](docs/report.md)):

| | |
|---|---|
| Retrieval, 412 docs / 240 answerable queries | dense (normalized) MRR **0.950**, R@1 0.917; raw text MRR 0.836; exact fingerprint 0.450 |
| Agent, 300 queries | abstention accuracy **0.910**, citation precision 0.977, fix correctness 0.917 |
| Fine-tuning | same ranking (MRR 0.948), unanswerable confidence 0.59 → 0.50 (better abstention signal) |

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
| 2 | Bug zoo + personal memory + eval dataset v1 | done |
| 3 | External KB ingestion with dedup and incremental updates | done |
| 4 | Hybrid retrieval (exact, BM25, dense, RRF, rerank) + retrieval benchmark | done |
| 5 | LangGraph agent with corrective loop, cited generation, citation verification | done |
| 6 | MCP server + demo client | done |
| 7 | Generation benchmark | done |
| 8 | Embedding fine-tuning, base vs fine-tuned | done |
| 9 | Streamlit web UI | done |
| 10 | Hardening, report, demo | done |

## Team

| Member | Focus |
|---|---|
| Khaled | Capture & store, normalization/fingerprinting/redaction, retrieval, LangGraph agent, MCP |
| Haider | Bug zoo & eval datasets, external KB ingestion, generation benchmark, fine-tuning, web UI |
| Ikram Ferchichi | Evaluation: bug zoo, questions and qrels, external KB ingestion prototype; supporting tasks ([docs/team-tasks.md](docs/team-tasks.md)) |
| Malak Ghannouchi | Supporting tasks: cross-platform testing, demo script, report figures ([docs/team-tasks.md](docs/team-tasks.md)) |

## Documentation

- [docs/pitch.md](docs/pitch.md) — the idea and why it matters
- [docs/report.md](docs/report.md) — results tables, findings and limitations (report material)
- [docs/demo.md](docs/demo.md) — live demo script
- [docs/handoff.md](docs/handoff.md) — step-by-step testing checklist for teammates
- [docs/architecture.md](docs/architecture.md) — system design
- [docs/decisions.md](docs/decisions.md) — design decision log
- [docs/data.md](docs/data.md) — data sources and licenses
- [docs/mcp.md](docs/mcp.md) — connecting MCP clients
- [docs/team-tasks.md](docs/team-tasks.md) — open tasks per team member
