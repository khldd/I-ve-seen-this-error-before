"""Demo MCP client: talks to the steb MCP server exactly like a coding agent would.

``python -m steb.mcp_client`` starts ``steb-mcp`` over stdio with the official MCP Python SDK,
lists its tools, and walks through the core story:

1. a script fails -> ``record_error``;
2. the developer fixes it -> ``link_fix``;
3. weeks later a *variant* of the same error appears (other file, other values) ->
   ``search_past_errors`` returns "you fixed this on <date> ..." and ``ask_steb`` answers with
   citations.

By default it uses a fresh temporary ``STEB_HOME`` so the demo never touches your real memory;
pass ``--home`` to run against a real one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from typing import Any

__all__ = ["run_demo", "main"]

_FAILING = "import json\nrows = json.loads(open(__file__).read().split('#DATA')[1])\n#DATA"
_VARIANT = (
    "Traceback (most recent call last):\n"
    '  File "/home/someone/projects/billing/sync.py", line 214, in fetch_rows\n'
    "    payload = json.loads(resp.text)\n"
    '  File "/usr/lib/python3.12/json/__init__.py", line 346, in loads\n'
    "    return _default_decoder.decode(s)\n"
    '  File "/usr/lib/python3.12/json/decoder.py", line 337, in decode\n'
    "    obj, end = self.raw_decode(s, idx=_w(s, 0).end())\n"
    '  File "/usr/lib/python3.12/json/decoder.py", line 355, in raw_decode\n'
    '    raise JSONDecodeError("Expecting value", s, err.value) from None\n'
    "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n"
)


def _content_json(result: Any) -> dict[str, Any]:
    if getattr(result, "structuredContent", None):
        data = result.structuredContent
        return data.get("result", data) if isinstance(data, dict) else {"result": data}
    text = "".join(getattr(c, "text", "") for c in result.content)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {"text": text}
    return value if isinstance(value, dict) else {"result": value}


def _show(title: str, data: Any) -> None:
    print(f"\n=== {title}")
    print(json.dumps(data, indent=2, ensure_ascii=False)[:2500])


async def run_demo(home: str | None = None, ask: bool = True) -> dict[str, Any]:
    """Run the demo against a freshly started steb MCP server.

    Args:
        home: ``STEB_HOME`` for the server (default: a new temporary directory).
        ask: Also call the ``ask_steb`` agent tool.

    Returns:
        The tool results of the final search and ask steps.
    """
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    home = home or tempfile.mkdtemp(prefix="steb-demo-")
    env = {**os.environ, "STEB_HOME": home}
    params = StdioServerParameters(command=sys.executable, args=["-m", "steb.mcp_server"], env=env)
    # Produce a real error to record.
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, "load_rows.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(_FAILING)
        proc = subprocess.run([sys.executable, script], capture_output=True, text=True, check=False)
    error_text = proc.stderr

    out: dict[str, Any] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        print("steb MCP tools:", ", ".join(t.name for t in listed.tools))

        rec = _content_json(
            await session.call_tool(
                "record_error",
                {
                    "error_text": error_text,
                    "command": "python load_rows.py",
                    "project": "billing",
                    "exit_code": proc.returncode,
                },
            )
        )
        _show("record_error", {k: rec.get(k) for k in ("record_id", "created", "headline")})

        fix = _content_json(
            await session.call_tool(
                "link_fix",
                {
                    "record_id": rec["record_id"],
                    "note": "the input was empty - check resp.status_code before json.loads",
                    "url": "https://docs.python.org/3/library/json.html#json.JSONDecodeError",
                },
            )
        )
        _show("link_fix", fix)

        found = _content_json(
            await session.call_tool("search_past_errors", {"error_text": _VARIANT, "k": 3})
        )
        top = found.get("results", [{}])[0] if found.get("results") else {}
        _show(
            "search_past_errors (variant of the same error)",
            {
                "citation": top.get("citation"),
                "exact_match": top.get("exact_match"),
                "confidence": top.get("confidence"),
                "fixes": top.get("fixes"),
            },
        )
        out["search"] = found

        if ask:
            answer = _content_json(await session.call_tool("ask_steb", {"error_text": _VARIANT}))
            _show("ask_steb", {k: answer.get(k) for k in ("answer", "citations", "abstained")})
            out["ask"] = answer
    return out


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point for the demo.

    Args:
        argv: Arguments (default: ``sys.argv[1:]``).

    Returns:
        Process exit code.
    """
    ap = argparse.ArgumentParser(description="steb MCP demo client")
    ap.add_argument("--home", help="STEB_HOME to use (default: a fresh temporary directory)")
    ap.add_argument("--no-ask", action="store_true", help="skip the ask_steb agent call")
    args = ap.parse_args(argv)
    asyncio.run(run_demo(args.home, ask=not args.no_ask))
    return 0
