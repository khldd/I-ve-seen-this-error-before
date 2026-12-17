# Team tasks

Who does what next. Khaled's phases (1, 4, 5, 6) are implemented; Haider owns phases 2, 3, 7, 8
and 9. Ikram and Malek take the supporting tasks below. They are self-contained, each ends in
its own pull request / commits, and none of them blocks the main phases. Commit your own work so
the history shows who built what.

## Handoff notes for Haider (interfaces you can build on)

- **Bug zoo -> memory (Phase 2).** Run each script through `uv run steb run -- python <script>`
  with `STEB_HOME` pointing at a dedicated folder, then `steb fix <id> --note ... --commit ...`.
  For the eval dataset, use the JSONL format in [eval/README.md](../eval/README.md); the
  retrieval harness is ready: `uv run python eval/scripts/run_retrieval.py --dataset ...`.
- **External KB (Phase 3).** For every document call
  `steb.ingest.pipeline.process(text, source=Source.STACKOVERFLOW, project="", title=..., url=...,
  solution=..., external_id="so:<id>", tags=[...])` and `Store.upsert_error(draft)`. Re-ingesting
  the same `external_id` with changed content updates the record in place (`content_changed`),
  BM25 is updated by triggers and embeddings on the next `steb index` / search. Deletes:
  `Store.delete(id)` cascades to everything.
- **Generation benchmark (Phase 7).** `StebAgent(...).run(error)` returns an `AgentAnswer` with
  `answer`, `abstained`, `citations`, `verification` (`citation_precision`, dropped claims) and
  `latency_s`; use `StebAgent(InProcessBackend(StebTools(store, retriever, settings)), settings)`
  on a benchmark store (see `tests/test_agent.py`).
- **Fine-tuning (Phase 8).** Pass `--embedding-model finetune/outputs/<dir>` to the retrieval
  runner; `SentenceTransformerEmbedder` accepts local paths, and embeddings are stored per model
  name, so base and fine-tuned models never mix.
- **Web UI (Phase 9).** Reuse `StebTools` (all methods return JSON-ready dicts) and `StebAgent`.

## Ikram — side quests

1. **Redaction and parser test corpus** (`tests/fixtures/`, `tests/test_redact.py`,
   `tests/test_parse.py`). Collect 20+ *real* error outputs you have seen (Python, pytest, Node,
   plus a few Java / Go / Rust ones for the generic fallback) and add them as fixtures with
   assertions on exception type, message and library frames. Add redaction cases for secret
   formats we don't cover yet (Stripe `sk_live_`, Azure connection strings, GCP service-account
   JSON, `.npmrc` tokens, Hugging Face `hf_` tokens). Every new rule needs a positive and a
   negative test. *Done when:* `uv run pytest` passes and any parser/redaction bug you found
   is either fixed or written up as an issue.
2. **MCP client setup check** ([docs/mcp.md](mcp.md)). Follow the doc on a fresh machine for
   Claude Desktop and VS Code, fix anything that is wrong or unclear, and add screenshots to
   `docs/img/`. *Done when:* both clients list the 7 steb tools and `search_past_errors` works.
3. **Report: related work section** (`docs/report/related-work.md`). 1–2 pages on Sentry-style
   issue grouping / fingerprinting, RAG for programming errors, corrective RAG (CRAG,
   Self-RAG), hybrid retrieval with Reciprocal Rank Fusion, and citation verification. Cite
   papers properly.

## Malek — side quests

1. **Cross-platform test run.** Run `uv sync && uv run pytest` and the CLI walkthrough in the
   README on macOS and/or Linux (WSL counts). Report failures as issues with the output; fix
   path or encoding problems in tests if they are only test bugs. Also check the PyTorch
   download size on Linux and, if it is the CUDA build, document a CPU-only alternative in the
   README.
2. **Demo script** (`docs/demo.md`). Write the step-by-step live demo from CLAUDE.md's "demo to
   keep in mind": a failing bug-zoo script in Claude Code, Claude calling steb through MCP and
   answering "you fixed this on <date> in commit <sha>", then the web UI and the benchmark
   dashboard. Include exact commands, a prepared `STEB_HOME`, timings, and a fallback plan if
   the network or the API key fails (`LLM_PROVIDER=fake` still answers extractively).
3. **Report figures** (`docs/report/figures/`). Draw the architecture diagram and the agent
   graph (from [architecture.md](architecture.md)) as clean SVG/PNG for the report and slides,
   and a table template for the benchmark results that reads from `eval/results/*.json`.

## Khaled — next

- Review Haider's phases as they land; tune `RELEVANCE_THRESHOLD` and the retrieval defaults on
  the real dataset (only from results files).
- Hardening (Phase 10): an `--auto-link` option for the success hint, configurable redaction
  allow-lists, and an LLM-graded relevance option for the agent as an ablation.
