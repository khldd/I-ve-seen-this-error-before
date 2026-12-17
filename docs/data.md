# Data sources and licenses

Raw data is never committed. Only download / prepare scripts are tracked; their output goes to
`data/raw/` and `data/processed/` (gitignored). Availability and licenses must be verified before
downloading, and recorded here.

| Source | What we use | How obtained | License / terms | Attribution | Status |
|---|---|---|---|---|---|
| Personal error memory | Errors captured by `steb run` and fixes added with `steb fix` | Captured locally on the user's machine | The user's own data; stays local in `data/steb.db` (gitignored) | — | implemented (Phase 1) |
| Bug zoo (ours) | 30 small scripts triggering real errors + reference fixes, and the 150 questions made from them | `eval/bug_zoo/`, `eval/datasets/` | Same as this repo | — | implemented (Phase 2) |
| Stack Overflow / Stack Exchange | 388 top-voted Python questions containing a traceback, with their accepted answer, for 20 exception types | Public Stack Exchange API v2.3 (`eval/scripts/fetch_stackoverflow.py`, anonymous quota: ~20 of 300 daily requests) into `data/raw/` (gitignored) | CC BY-SA 2.5 / 3.0 / 4.0 depending on the post date | Kept with every record: link, answer author, license (shown in citations) | implemented (Phase 3) |
| GitHub issues | Issues with stack traces + linked fix PRs | `steb ingest --source github` accepts the same JSON format; no fetch script yet | Per-repository license; GitHub Terms of Service | Link to issue / PR | format supported, not collected |

## Notes

- Everything ingested passes through secret redaction before storage or embedding. For the
  personal memory this is enforced by the store itself: it only accepts raw text and redacts it
  (as well as the command line and fix notes) before writing. Redaction is pattern based, so it
  is best effort: a secret with no recognizable shape and no revealing name can slip through.
- Each stored external record keeps its source URL, author (where required), and license so that
  answers can cite and attribute it.
