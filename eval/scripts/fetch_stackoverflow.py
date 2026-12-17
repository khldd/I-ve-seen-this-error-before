"""Fetch a small Stack Overflow knowledge base through the public Stack Exchange API.

For each common Python exception, the most voted questions that contain a traceback and have an
accepted answer are downloaded together with that answer. The result is a JSON Lines file
ready for ``steb ingest``:

    uv run python eval/scripts/fetch_stackoverflow.py            # -> data/raw/stackoverflow.jsonl
    uv run steb ingest data/raw/stackoverflow.jsonl --source stackoverflow

Content is CC BY-SA (4.0 for recent posts, 3.0/2.5 for older ones): every document keeps its
link, the answer's author and the license, and ``steb`` shows them when citing. Raw data is
never committed (``data/raw/`` is gitignored). Anonymous API use allows 300 requests per day;
this script needs about 20.
"""

import argparse
import gzip
import html
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

API = "https://api.stackexchange.com/2.3"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "data" / "raw" / "stackoverflow.jsonl"

# The exceptions of the bug zoo plus a few frequent library errors.
QUERIES = (
    "AttributeError",
    "FileNotFoundError",
    "ImportError cannot import name",
    "IndexError",
    "KeyError",
    "ModuleNotFoundError",
    "NameError",
    "OverflowError",
    "RecursionError",
    "RuntimeError dictionary changed size",
    "SyntaxError",
    "TypeError",
    "UnboundLocalError",
    "UnicodeDecodeError",
    "ValueError",
    "ZeroDivisionError",
    "JSONDecodeError",
    "TimeoutExpired",
    "DataFrame object has no attribute append",
    "SettingWithCopyWarning",
)


def get(path: str, **params: object) -> dict:
    """Call the Stack Exchange API and return the decoded JSON (responses are gzipped)."""
    query = urllib.parse.urlencode({"site": "stackoverflow", **params})
    request = urllib.request.Request(  # noqa: S310 - fixed https endpoint
        f"{API}{path}?{query}", headers={"User-Agent": "steb-course-project/0.1"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        raw = response.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    data = json.loads(raw)
    if "error_id" in data:
        raise RuntimeError(f"API error {data['error_id']}: {data.get('error_message')}")
    if data.get("backoff"):
        time.sleep(int(data["backoff"]))
    return data


def html_to_text(body: str) -> str:
    """Turn a post's HTML into plain text, keeping code blocks and line breaks."""
    text = re.sub(r"<pre[^>]*><code[^>]*>", "\n", body)
    text = re.sub(r"</code></pre>", "\n", text)
    text = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>", "\n", text)
    text = re.sub(r"<li>", "- ", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def license_for(created: int) -> str:
    """Return the CC BY-SA version that applies to a post created at this Unix time."""
    when = datetime.fromtimestamp(created, UTC)
    if when >= datetime(2018, 5, 2, tzinfo=UTC):
        return "CC BY-SA 4.0"
    if when >= datetime(2011, 4, 8, tzinfo=UTC):
        return "CC BY-SA 3.0"
    return "CC BY-SA 2.5"


def main() -> None:
    """Download questions and accepted answers and write the JSON Lines file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-query", type=int, default=25, help="questions per exception")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    questions: dict[int, dict] = {}
    for query in QUERIES:
        data = get(
            "/search/advanced",
            q=query,
            body="Traceback",
            tagged="python",
            accepted="True",
            sort="votes",
            order="desc",
            pagesize=args.per_query,
            filter="withbody",
        )
        for item in data["items"]:
            questions.setdefault(item["question_id"], item)
        print(f"{query}: {len(data['items'])} questions (quota left {data['quota_remaining']})")

    answer_ids = [q["accepted_answer_id"] for q in questions.values() if "accepted_answer_id" in q]
    answers: dict[int, dict] = {}
    for start in range(0, len(answer_ids), 100):
        chunk = ";".join(str(a) for a in answer_ids[start : start + 100])
        for item in get(f"/answers/{chunk}", pagesize=100, filter="withbody")["items"]:
            answers[item["answer_id"]] = item

    args.out.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with args.out.open("w", encoding="utf-8", newline="\n") as handle:
        for qid, q in questions.items():
            answer = answers.get(q.get("accepted_answer_id", -1))
            if answer is None:
                continue
            doc = {
                "id": qid,
                "title": html.unescape(q["title"]),
                "body": html_to_text(q["body"]),
                "answer": html_to_text(answer["body"]),
                "url": q["link"],
                "tags": q.get("tags", []),
                "author": html.unescape(answer.get("owner", {}).get("display_name", "unknown")),
                "license": license_for(answer["creation_date"]),
                "score": q.get("score", 0),
            }
            handle.write(json.dumps(doc, ensure_ascii=False) + "\n")
            written += 1
    print(f"{written} question/answer pairs written to {args.out}")


if __name__ == "__main__":
    main()
