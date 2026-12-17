# Handoff — testing checklist

State on 2026-12-17: all phases are on `main`. This page is for whoever picks the project up to
test it end to end on their own machine before the presentation. Each step says what you should
see. If something differs, note the command, the output and your OS.

## 1. Install and run the tests (5 min)

```powershell
git clone https://github.com/khldd/I-ve-seen-this-error-before.git
cd I-ve-seen-this-error-before
uv sync
Copy-Item .env.example .env
```

In `.env`, set `LLM_PROVIDER=fake` unless you have an API key (everything works without one:
answers are then built from the stored records, with citations).

```powershell
uv run pytest
uv run ruff check .
```

Expected: all tests pass (206 at the time of writing), `All checks passed!`. The first run
downloads two small models from Hugging Face (~180 MB).

## 2. Build the demo data (5-10 min)

```powershell
uv run python eval/scripts/fetch_stackoverflow.py
uv run steb ingest data/raw/stackoverflow.jsonl --source stackoverflow
uv run python eval/scripts/03-build_memory.py
uv run steb list
```

Expected: `388 question/answer pairs written`, `388 inserted ... embedded 388`,
`recorded 24 bugs with their fixes`, and `steb list` shows 24 `fixed` records.
Running `steb ingest` a second time must say `388 unchanged`.

## 3. The demo commands (docs/demo.md)

```powershell
uv run steb run -- python eval/bug_zoo/cases/key_error_config/buggy.py
```

Expected: the traceback, then `steb: seen this error before: #..., 2 times` and the fix note.

```powershell
uv run python eval/bug_zoo/cases/zero_division_empty_list/buggy.py 2>&1 | uv run steb ask - -v
uv run python eval/bug_zoo/cases/key_error_environment/buggy.py 2>&1 | uv run steb ask - -v
```

Expected: the first answers with `[#id]` citations and the fix; the second (a bug that is *not*
in the memory) says it hasn't seen it and does not invent a fix.

```powershell
uv run python -m steb.mcp_client
```

Expected: the 7 MCP tools are listed, then record_error / link_fix / search / ask_steb outputs.

## 4. Web UI

```powershell
uv run streamlit run src/steb/web/app.py
```

Click through Ask (paste any traceback from step 3), Memory (filters, timeline, pick a record),
Search, Benchmarks (pick a results file). Ask a second question too.

## 5. MCP in Claude Code (optional, for the live demo)

The repo has a `.mcp.json`. Start Claude Code in the repo folder with a longer MCP start-up
timeout (the server loads two models before it answers):

```powershell
$env:MCP_TIMEOUT = "120000"; claude
```

Approve the `steb` server, then ask: "Run python eval/bug_zoo/cases/index_error_empty_results/buggy.py
and fix it". Claude Code should call `search_past_errors` / `ask_steb` and cite the record.

## 6. Benchmarks (optional, 20-30 min, CPU)

```powershell
uv run python eval/scripts/02-build_zoo_dataset.py
uv run python eval/scripts/run_retrieval.py --dataset eval/datasets/zoo_hard --no-save
uv run python eval/scripts/run_generation.py --limit 50 --no-save
```

Expected: the retrieval table matches `docs/report.md` (BM25 and dense rows exactly; latency
differs per machine). `02-build_zoo_dataset.py` must not modify any tracked file
(`git status` stays clean).

## Known limitations to mention if asked

See `docs/report.md` -> Limitations. In short: synthetic bug zoo, threshold tuned on the eval set,
no LLM in the reported generation run, cross-encoder not useful for abstention.
