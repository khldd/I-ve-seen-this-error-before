# Demo script (about 8 minutes)

Everything runs locally on a laptop. Do steps 0 and 1 **before** the presentation (they take a few
minutes the first time because of model loading).

## 0. Setup (once, before)

```powershell
uv sync
Copy-Item .env.example .env        # LLM_PROVIDER=fake works offline; add ANTHROPIC_API_KEY for real LLM answers
uv run python eval/scripts/fetch_stackoverflow.py                      # ~400 Stack Overflow Q&As (CC BY-SA)
uv run steb ingest data/raw/stackoverflow.jsonl --source stackoverflow  # external knowledge base
uv run python eval/scripts/03-build_memory.py                          # 24 bug-zoo errors + their fixes
```

Check: `uv run steb list` shows the bug-zoo records as `fixed`.

## 1. The pitch (30 s)

"You fixed this error three months ago. You don't remember how. steb does."

## 2. Capture and recall in the terminal (2 min)

```powershell
uv run steb run -- python eval/bug_zoo/cases/key_error_config/buggy.py
```

The script crashes with `KeyError: 'timeout'`. steb recognizes it **from a different path and
command** (same fingerprint after normalization) and prints the fix you wrote last time.

Show a brand-new error being captured and fixed:

```powershell
uv run steb run -- python -c "import json; json.loads('{')"
uv run steb fix <id> --note "close the brace" --url https://docs.python.org/3/library/json.html
uv run steb run -- python -c "import json; json.loads('{')"     # -> "last time you fixed it ..."
```

## 3. Ask with citations (1 min)

```powershell
uv run python eval/bug_zoo/cases/zero_division_empty_list/buggy.py 2>&1 | uv run steb ask - -v
```

Point at: the cited record id `[#...]`, the agent trace (parse -> exact match -> answer ->
verify citations). Then an error that is **not** in memory:

```powershell
uv run python eval/bug_zoo/cases/key_error_environment/buggy.py 2>&1 | uv run steb ask - -v
```

steb does not pretend: it abstains or answers from Stack Overflow with the link.

## 4. MCP inside Claude Code (2 min) — requirement R2

The repo ships a `.mcp.json`, so Claude Code started in this folder has the `steb` server.
Start Claude Code with a longer MCP start-up timeout (the server loads its models first, ~20 s):

```powershell
$env:MCP_TIMEOUT = "120000"; claude
```

Approve the `steb` server on first start (`/mcp` shows it connected), then ask Claude Code:

> Run `python eval/bug_zoo/cases/index_error_empty_results/buggy.py` and fix it.

Claude Code calls `search_past_errors` (or `ask_steb`) and answers "you fixed this on <date>:
check `if results` before `results[0]`" with the record citation. Backup if Claude Code is not
available: `uv run python -m steb.mcp_client` (scripted MCP client calling the tools).

## 5. Web UI (1.5 min) — requirement R5

```powershell
uv run streamlit run src/steb/web/app.py
```

* **Ask**: paste a traceback, get the cited answer and the agent trace.
* **Memory**: filters (source, status, project, language), timeline, record details with
  occurrences and fixes.
* **Benchmarks**: pick `retrieval_zoo_hard_*.json` -> table and MRR chart; then the fine-tuning
  comparison and the generation results.

## 6. Results slide (1 min) — requirements R4 and R7

Numbers come from the files in `eval/results/` (see `docs/report.md` for the tables).
Key messages: normalization matters (raw vs normalized), exact fingerprints alone miss renamed
variants, dense beats BM25 on message-only queries, the cross-encoder is useless for abstention
(saturated scores), fine-tuning result, honest limitations.
