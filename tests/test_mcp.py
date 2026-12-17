"""End-to-end test: start the real MCP server over stdio and call its tools."""

import asyncio
from pathlib import Path

from steb.agent.backend import MCPBackend
from steb.agent.graph import StebAgent
from steb.config import Settings

ERR = (
    "Traceback (most recent call last):\n"
    '  File "/x/app.py", line 3, in <module>\n'
    "    d['k']\n"
    "KeyError: 'k'\n"
)


def test_mcp_server_tools_and_agent(tmp_path: Path) -> None:
    env = {
        "STEB_HOME": str(tmp_path),
        "LLM_PROVIDER": "fake",
        "EMBEDDING_MODEL": "hashing",
        "RERANKER_MODEL": "overlap",
        "AGENT_RETRIEVAL_MODE": "hybrid",
    }
    backend = MCPBackend(env=env)

    async def scenario() -> dict:
        names = await backend.tool_names()
        rec = await backend.call("record_error", error_text=ERR, project="demo")
        fix = await backend.call("link_fix", record_id=rec["record_id"], note="use d.get('k')")
        found = await backend.search_past_errors(ERR.replace("line 3", "line 30"), k=2)
        return {"names": names, "rec": rec, "fix": fix, "found": found}

    out = asyncio.run(scenario())
    assert {
        "search_past_errors",
        "get_fix",
        "record_error",
        "link_fix",
        "search_knowledge_base",
        "ask_steb",
    } <= set(out["names"])
    assert out["rec"]["created"] is True
    assert out["fix"]["status"] == "resolved"
    top = out["found"]["results"][0]
    assert top["exact_match"] and top["fixes"][0]["note"] == "use d.get('k')"

    agent = StebAgent(
        MCPBackend(env=env),
        Settings(llm_provider="fake", relevance_threshold=0.3, agent_retrieval_mode="hybrid"),
        use_llm=False,
    )
    res = agent.run(ERR)
    assert not res.abstained and res.backend == "mcp"
    assert "d.get('k')" in res.answer
