# Evaluation datasets

`bug_zoo_v1.jsonl` contains 18 frozen questions for the six bug-zoo scenarios: three query
variants per bug (a direct error, a paraphrase, and a fix-oriented question). Query ids are
unique and stable.

`qrels_v1.tsv` is in standard trec-style form:

```text
query_id document_id relevance
```

Each relevant document is a bug-zoo case id. All relevance judgments in v1 are binary.
