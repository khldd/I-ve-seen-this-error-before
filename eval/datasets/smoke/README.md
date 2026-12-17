# smoke dataset

A tiny hand-written dataset (12 documents, 16 queries) used **only to check that the retrieval
benchmark harness works** (`tests/test_benchmark.py`). It is not an evaluation set: its numbers
must not appear in the report. The real evaluation datasets come from the bug zoo (Phase 2) and
the external knowledge base (Phase 3) and follow the same format, documented in
`src/steb/retrieval/benchmark.py`.
