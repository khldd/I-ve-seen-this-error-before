"""Write the tiny ``eval/datasets/smoke`` dataset used to test the benchmark harness.

The smoke dataset is hand-written and only checks that the harness runs end to end; it is not
an evaluation set. Usage: ``uv run python eval/scripts/make_smoke_dataset.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "datasets" / "smoke"
WIN = "C:\\Users\\ana\\work\\proj\\job.py"


def tb(
    exc: str,
    path: str = "/home/dev/zoo/app.py",
    line: int = 7,
    func: str = "main",
    code: str = "run()",
    lib: tuple[str, int, str] | None = None,
) -> str:
    """Build a Python traceback."""
    s = f'Traceback (most recent call last):\n  File "{path}", line {line}, in {func}\n    {code}\n'
    if lib:
        s += (
            f'  File "/home/dev/.venv/lib/python3.12/site-packages/{lib[0]}", line {lib[1]}, '
            f"in {lib[2]}\n    return impl()\n"
        )
    return s + exc + "\n"


DOCS = [
    ("s-001", "key", tb("KeyError: 'database_url'", code="cfg['database_url']"),
     "use cfg.get('database_url') with a default"),
    ("s-002", "attribute",
     tb("AttributeError: 'DataFrame' object has no attribute 'append'", code="df = df.append(row)",
        lib=("pandas/core/generic.py", 6299, "__getattr__")),
     "DataFrame.append was removed in pandas 2.0; use pd.concat"),
    ("s-003", "import", tb("ModuleNotFoundError: No module named 'yaml'", code="import yaml"),
     "pip install pyyaml"),
    ("s-004", "value",
     tb("ValueError: invalid literal for int() with base 10: 'abc'", code="int(s)"),
     "validate input before int()"),
    ("s-005", "index", tb("IndexError: list index out of range", code="items[3]"),
     "check len(items) first"),
    ("s-006", "type", tb('TypeError: can only concatenate str (not "int") to str', code="'n=' + n"),
     "use an f-string"),
    ("s-007", "file",
     tb("FileNotFoundError: [Errno 2] No such file or directory: 'data/input.csv'", code="open(p)"),
     "resolve the path relative to __file__"),
    ("s-008", "encoding",
     tb("UnicodeDecodeError: 'charmap' codec can't decode byte 0x9d in position 2213: "
        "character maps to <undefined>", code="f.read()"),
     "open(..., encoding='utf-8')"),
    ("s-009", "json",
     tb("json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
        code="json.loads(body)"),
     "response body was empty; check the status code first"),
    ("s-010", "shape",
     tb("ValueError: operands could not be broadcast together with shapes (3,) (4,)", code="a + b"),
     "align array lengths"),
]  # fmt: skip

KB = [
    {
        "doc_id": "kb-001",
        "source": "stackoverflow",
        "category": "import",
        "title": "ImportError: No module named requests",
        "text": "ModuleNotFoundError: No module named 'requests'",
        "solution": "Install it into the active environment: python -m pip install requests",
        "url": "https://stackoverflow.com/q/17309288",
    },
    {
        "doc_id": "kb-002",
        "source": "github",
        "category": "attribute",
        "title": "np.float removed in numpy 1.24",
        "text": "AttributeError: module 'numpy' has no attribute 'float'",
        "solution": "Replace np.float with float or np.float64",
        "url": "https://github.com/numpy/numpy/issues/22955",
    },
]

QUERIES = [
    ("q-001", ["s-001"], "key",
     tb("KeyError: 'database_url'", path=WIN, line=88, func="load",
        code="settings['database_url']")),
    ("q-002", ["s-002"], "attribute",
     tb("AttributeError: 'DataFrame' object has no attribute 'append'", path=WIN, line=12,
        code="out = out.append(r, ignore_index=True)",
        lib=("pandas/core/generic.py", 6204, "__getattr__"))),
    ("q-003", ["s-003"], "import", "ModuleNotFoundError: No module named 'yaml'"),
    ("q-004", ["s-004"], "value",
     tb("ValueError: invalid literal for int() with base 10: '12a'", path=WIN, line=3)),
    ("q-005", ["s-005"], "index",
     tb("IndexError: list index out of range", path="/srv/x.py", line=400, func="pick")),
    ("q-006", ["s-006"], "type",
     tb('TypeError: can only concatenate str (not "int") to str', path=WIN, line=9)),
    ("q-007", ["s-007"], "file",
     tb("FileNotFoundError: [Errno 2] No such file or directory: 'C:\\\\tmp\\\\report 2.csv'",
        path=WIN)),
    ("q-008", ["s-008"], "encoding",
     "UnicodeDecodeError: 'charmap' codec can't decode byte 0x81 in position 77: "
     "character maps to <undefined>"),
    ("q-009", ["s-009"], "json",
     tb("json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)", path=WIN)),
    ("q-010", ["s-010"], "shape",
     "ValueError: operands could not be broadcast together with shapes (10,) (12,)"),
    ("q-011", ["kb-001"], "import", "ModuleNotFoundError: No module named 'requests'"),
    ("q-012", ["kb-002"], "attribute",
     "AttributeError: module 'numpy' has no attribute 'float'. `np.float` was a deprecated alias"),
    ("q-013", ["s-002"], "attribute", "pandas: 'DataFrame' has no attribute append anymore?"),
    ("q-014", ["s-008"], "encoding",
     "reading a text file on windows fails with UnicodeDecodeError charmap codec"),
    ("q-015", [], "unanswerable",
     "PermissionError: [WinError 5] Access is denied: 'C:\\\\Windows\\\\System32\\\\drivers'"),
    ("q-016", [], "unanswerable",
     "RecursionError: maximum recursion depth exceeded while calling a Python object"),
]  # fmt: skip


def main() -> None:
    """Write corpus.jsonl and queries.jsonl."""
    OUT.mkdir(parents=True, exist_ok=True)
    corpus = [
        {"doc_id": d, "category": c, "text": t, "project": "zoo", "fix_note": fx}
        for d, c, t, fx in DOCS
    ] + KB
    corpus[1]["packages"] = {"pandas": "2.2.3"}
    queries = [{"qid": q, "relevant": r, "category": c, "query": t} for q, r, c, t in QUERIES]
    queries[1]["packages"] = {"pandas": "2.2.3"}
    for name, rows in (("corpus.jsonl", corpus), ("queries.jsonl", queries)):
        with (OUT / name).open("w", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
    print(f"wrote {len(corpus)} documents and {len(queries)} queries to {OUT}")


if __name__ == "__main__":
    main()
