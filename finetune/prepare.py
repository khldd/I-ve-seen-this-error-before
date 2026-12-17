"""Prepare the fine-tuning data for the embedding experiment (requirement R7).

Training pairs are (query, positive document, hard negative document) triplets:

* **Bug zoo, train split.** The 24 in-memory bugs are split by bug (one bug = one fingerprint
  cluster) into a train half and a test half, so variants of the same bug never appear on both
  sides. For a train bug, every variant of step 1 (full error and message-only) is a query; the
  positive is the bug's original error; the hard negative is another train bug's original error,
  preferring one with the same exception type.
* **Stack Overflow.** Each question becomes a pair: query = the last exception line found in
  the question (what a developer would paste), positive = title + question; hard negative =
  another question raising the same exception type, picked by highest lexical overlap.

The test split (``finetune/data/test_bugs.json``) is the other half of the bugs plus the
held-out bugs; ``finetune/compare.py`` evaluates base and fine-tuned models on the
``zoo_hard`` benchmark restricted to those bugs.

Run from the repository root:   uv run --group finetune python finetune/prepare.py
"""

import json
import random
import re
from collections import defaultdict
from pathlib import Path

from steb.zoo.build import message_only, original_errors, read_jsonl, write_json, write_jsonl
from steb.zoo.catalog import load_catalog

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "finetune" / "data"
KB_FILE = ROOT / "data" / "raw" / "stackoverflow.jsonl"
SEED = 13
_EXC_LINE = re.compile(
    r"^\s*([A-Za-z_][\w.]*(?:Error|Exception|Warning|Expired)):.*$", re.MULTILINE
)


def split_bugs(bug_ids: list[str], seed: int = SEED) -> tuple[list[str], list[str]]:
    """Split bug ids in two halves, deterministically.

    Args:
        bug_ids: The in-memory bug ids.
        seed: Random seed.

    Returns:
        ``(train ids, test ids)``.
    """
    shuffled = sorted(bug_ids)
    random.Random(seed).shuffle(shuffled)
    half = len(shuffled) // 2
    return sorted(shuffled[:half]), sorted(shuffled[half:])


def tokens(text: str) -> set[str]:
    """Lower-cased word set, for picking lexically close hard negatives."""
    return set(re.findall(r"[a-z_]{3,}", text.lower()))


def zoo_triplets(train_ids: list[str], rng: random.Random) -> list[dict[str, str]]:
    """Triplets from the variants of the train bugs."""
    cases = [c for c in load_catalog() if c.id in train_ids]
    originals = original_errors(cases)
    exc = {c.id: c.exc_type for c in cases}
    questions = [q for q in read_jsonl(ROOT / "eval" / "datasets" / "questions.jsonl")]
    rows: list[dict[str, str]] = []
    for q in questions:
        bug = str(q["source"])
        if bug not in originals:
            continue
        same = [b for b in originals if b != bug and exc[b] == exc[bug]]
        others = same or [b for b in originals if b != bug]
        for query in (str(q["question"]), message_only(str(q["question"]))):
            rows.append(
                {
                    "anchor": query,
                    "positive": originals[bug],
                    "negative": originals[rng.choice(others)],
                }
            )
    return rows


def kb_triplets(rng: random.Random) -> list[dict[str, str]]:
    """Triplets from the Stack Overflow knowledge base."""
    if not KB_FILE.is_file():
        return []
    docs = []
    for row in read_jsonl(KB_FILE):
        text = f"{row['title']}\n\n{row['body']}"
        found = _EXC_LINE.findall(str(row["body"]))
        lines = [m.group(0).strip() for m in _EXC_LINE.finditer(str(row["body"]))]
        if not lines:
            continue
        docs.append({"text": text, "query": lines[-1][:300], "exc": found[-1], "tok": tokens(text)})
    by_exc: dict[str, list[int]] = defaultdict(list)
    for i, d in enumerate(docs):
        by_exc[d["exc"]].append(i)
    rows = []
    for i, d in enumerate(docs):
        pool = [j for j in by_exc[d["exc"]] if j != i] or [j for j in range(len(docs)) if j != i]
        j = max(pool, key=lambda k: (len(d["tok"] & docs[k]["tok"]), rng.random()))
        rows.append({"anchor": d["query"], "positive": d["text"], "negative": docs[j]["text"]})
    return rows


def main() -> None:
    """Write ``finetune/data/train.jsonl`` and ``finetune/data/test_bugs.json``."""
    rng = random.Random(SEED)
    cases = load_catalog()
    in_memory = [c.id for c in cases if c.in_memory]
    train_ids, test_ids = split_bugs(in_memory)
    zoo = zoo_triplets(train_ids, rng)
    kb = kb_triplets(rng)
    rows = zoo + kb
    rng.shuffle(rows)
    write_jsonl(OUT / "train.jsonl", rows)
    held_out = [c.id for c in cases if not c.in_memory]
    write_json(
        OUT / "test_bugs.json",
        {"seed": SEED, "train_bugs": train_ids, "test_bugs": test_ids, "held_out": held_out},
    )
    print(f"{len(zoo)} zoo + {len(kb)} stack overflow triplets; test bugs: {len(test_ids)}")
    print(json.dumps({"train": train_ids, "test": test_ids}, indent=1))


if __name__ == "__main__":
    main()
