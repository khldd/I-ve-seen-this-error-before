# Data sources and licenses

Raw data is never committed. Only download / prepare scripts are tracked; their output goes to
`data/raw/` and `data/processed/` (gitignored). Availability and licenses must be verified before
downloading, and recorded here.

| Source | What we use | How obtained | License / terms | Attribution | Status |
|---|---|---|---|---|---|
| Personal error memory | Errors captured by `steb run` and fixes added with `steb fix` | Captured locally on the user's machine | The user's own data; stays local in `data/steb.db` (gitignored) | — | implemented (Phase 1) |
| Bug zoo (ours) | Small scripts triggering real errors + reference fixes | `eval/bug_zoo/` | Same as this repo | — | implemented (Phase 2) |
| Stack Overflow / Stack Exchange | Python-tagged Q&A subset + duplicate-question links | JSON/JSONL ingestion is implemented; live download route remains TBD | CC BY-SA (version depends on post date) | Required: link to post + author | ingestion ready; source access to verify (Phase 3) |
| GitHub issues | Issues with stack traces + linked fix PRs from a few popular Python libraries | JSON/JSONL ingestion is implemented; live API collection remains TBD | Per-repository license; GitHub Terms of Service | Link to issue / PR | ingestion ready; source access to verify (Phase 3) |

## Notes

- Everything ingested passes through secret redaction before storage or embedding. For the
  personal memory this is enforced by the store itself: it only accepts raw text and redacts it
  (as well as the command line and fix notes) before writing. Redaction is pattern based, so it
  is best effort: a secret with no recognizable shape and no revealing name can slip through.
- Each stored external record keeps its source URL, author (where required), and license so that
  answers can cite and attribute it.
