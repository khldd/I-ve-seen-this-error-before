# eval/

Benchmarks for steb (requirement R4).

## Phase 2 contents

- `bug_zoo/` — reproducible Python 3.11+ scripts that trigger common real errors, with reference
  fixes and variants. Run them through `steb run` to build a realistic personal memory.
- `datasets/` — frozen v1 data: natural-language questions, bug zoo query variants, and qrels
  that map each query to its relevant bug.
- `scripts/` — validation and future benchmark runners.
- `results/` — results files produced by future benchmark runners. Results must be reproducible
  and logged with the git commit hash and configuration.

Build the v1 dataset by running the bug zoo and then linking the queries in
`datasets/bug_zoo_v1.jsonl` to the fingerprint stored by steb. The frozen files are hand-maintained;
do not overwrite them during a benchmark run.
