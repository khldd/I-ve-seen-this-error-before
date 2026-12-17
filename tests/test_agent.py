import asyncio
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from steb.agent.backend import InProcessBackend, parse_tool_output
from steb.agent.citations import extract_citations, split_claims, support_score, verify_answer
from steb.agent.graph import StebAgent, extractive_answer
from steb.config import Settings
from steb.ingest.pipeline import process
from steb.mcp_server.tools import StebTools
from steb.retrieval.dense import HashingEmbedder
from steb.retrieval.hybrid import Retriever
from steb.retrieval.rerank import OverlapReranker
from steb.store.models import CaptureContext, Source
from steb.store.sqlite import Store

JSON_ERR = (
    "Traceback (most recent call last):\n"
    '  File "/home/a/billing/sync.py", line 9, in fetch\n'
    "    json.loads(body)\n"
    "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n"
)


def settings(**kw: Any) -> Settings:
    base = {
        "llm_provider": "fake",
        "embedding_model": "hashing",
        "reranker_model": "overlap",
        "agent_retrieval_mode": "hybrid",
        "relevance_threshold": 0.3,
        "agent_max_corrective_loops": 2,
    }
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def tools() -> StebTools:
    store = Store(":memory:")
    ctx = CaptureContext(command="python sync.py", project="billing", exit_code=1)
    rid = store.upsert_error(process(JSON_ERR, ctx)[0]).record_id
    store.link_fix(rid, commit_sha="a1b2c3d4e5f6", note="empty body: check status code first")
    kb, _ = process(
        "ModuleNotFoundError: No module named 'yaml'",
        source=Source.STACKOVERFLOW,
        project="",
        title="No module named yaml",
        url="https://stackoverflow.com/q/14261614",
        solution="The module is provided by the PyYAML package: pip install pyyaml",
        external_id="so:14261614",
    )
    store.upsert_error(kb)
    s = settings()
    retriever = Retriever(store, HashingEmbedder(), OverlapReranker(), settings=s)
    return StebTools(store, retriever, s)


def agent(tools: StebTools, llm: Any = None, **kw: Any) -> StebAgent:
    s = settings(**kw)
    return StebAgent(InProcessBackend(tools), s, llm=llm, use_llm=llm is not None)


# ---------------------------------------------------------------- citations


def test_extract_and_split() -> None:
    text = "Fixed in commit abc [#3]. Also see [record #7] and [#3].\n- bullet line [#9]"
    assert extract_citations(text) == [3, 7, 9]
    assert split_claims(text) == [
        "Fixed in commit abc [#3].",
        "Also see [record #7] and [#3].",
        "- bullet line [#9]",
    ]


def test_support_score() -> None:
    src = "json.decoder.JSONDecodeError Expecting value; fix: check status code before parsing"
    assert support_score("Check the status code before parsing [#1].", src) == 1.0
    assert support_score("Reinstall the database driver and reboot [#1].", src) < 0.35


def test_verify_answer_drops_bad_claims_and_repairs() -> None:
    sources = {
        1: {
            "headline": "KeyError: 'database_url'",
            "fixes": [{"note": "use settings.get with a default value"}],
        },
    }
    answer = (
        "Use settings.get with a default value [#1]. "
        "Upgrade your operating system kernel immediately [#1]. "
        "This claim cites a record that does not exist at all [#99]. "
        "KeyError database_url happens, use settings get default value."
    )
    v = verify_answer(answer, sources)
    assert v.ok
    assert v.citations == [1]
    assert 99 in v.invalid_citations
    assert "kernel" not in v.answer
    assert v.repaired  # the uncited but supported sentence got [#1]
    assert v.citation_precision is not None and v.citation_precision < 1.0


def test_verify_answer_nothing_supported() -> None:
    v = verify_answer("Completely unrelated advice about gardening tomatoes [#1].", {1: {}})
    assert not v.ok


# ---------------------------------------------------------------- tool plumbing


def test_parse_tool_output() -> None:
    assert parse_tool_output('{"a": 1}') == {"a": 1}
    assert parse_tool_output([{"type": "text", "text": '{"b": '}, {"type": "text", "text": "2}"}])
    assert parse_tool_output("not json")["error"] == "not json"
    assert parse_tool_output([1, 2]) == {"result": 12}


def test_tools_roundtrip(tools: StebTools) -> None:
    res = tools.search_past_errors(JSON_ERR.replace("line 9", "line 99"), k=2)
    top = res["results"][0]
    assert top["exact_match"] and top["citation"] == "record #1"
    assert top["fixes"][0]["commit"] == "a1b2c3d4e5f6"
    kb = tools.search_knowledge_base("No module named 'yaml'", k=1)
    assert kb["results"][0]["url"].startswith("https://stackoverflow.com")
    new = tools.record_error("ValueError: brand new problem", command="python x.py", project="p")
    assert new["created"] and not new["seen_before"]
    again = tools.record_error("ValueError: brand new problem", project="p")
    assert again["seen_before"] and again["occurrence_count"] == 2
    fix = tools.link_fix(new["record_id"], note="fixed it")
    assert fix["status"] == "resolved"
    assert tools.link_fix(999, note="x")["error"]
    assert tools.get_fix(999)["error"]
    assert tools.get_fix(new["record_id"])["fixes"][0]["note"] == "fixed it"
    assert len(tools.list_recent_errors()["results"]) == 3


# ---------------------------------------------------------------- agent (extractive)


def test_exact_match_answer(tools: StebTools) -> None:
    variant = JSON_ERR.replace("/home/a/billing/sync.py", "C:\\Users\\b\\other.py")
    res = agent(tools).run(variant)
    assert not res.abstained
    assert "[#1]" in res.answer and "a1b2c3d4e5" in res.answer
    assert res.citations[0]["record_id"] == 1
    assert res.citations[0]["commit"] == "a1b2c3d4e5f6"
    assert any(t.startswith("exact_match_lookup: 1") for t in res.trace)
    assert res.llm == "extractive"


def test_knowledge_base_answer(tools: StebTools) -> None:
    res = agent(tools).run("ModuleNotFoundError: No module named 'yaml'")
    assert not res.abstained
    assert "pyyaml" in res.answer.lower()
    assert res.citations[0]["url"].startswith("https://stackoverflow.com")


def test_abstains_after_bounded_loops(tools: StebTools) -> None:
    res = agent(tools, relevance_threshold=0.99).run(
        "PermissionError: [WinError 5] Access is denied: 'C:\\\\Windows\\\\drivers'"
    )
    assert res.abstained
    assert res.iterations == 2
    assert sum(t.startswith("rewrite_query") for t in res.trace) == 2
    assert "haven't seen this error" in res.answer


def test_extractive_mentions_version_mismatch() -> None:
    hit = {
        "record_id": 4,
        "source": "captured",
        "headline": "X",
        "occurrence_count": 2,
        "last_seen": "2026-01-01",
        "fixes": [],
        "version_check": "mismatch",
        "version_notes": ["pandas: record 1.5.3 vs yours 2.2.0"],
    }
    text = extractive_answer([hit])
    assert "pandas: record 1.5.3 vs yours 2.2.0" in text and "No fix was recorded" in text


# ---------------------------------------------------------------- agent (LLM path, scripted)


def test_llm_answer_is_verified(tools: StebTools) -> None:
    llm = FakeListChatModel(
        responses=[
            "Last time the body was empty: check the status code first, commit a1b2c3d4e5 [#1]. "
            "You should also downgrade Python to version 2.7 [#1]. "
            "See the issue tracker [#42].",
            '{"0": true, "1": false, "2": false}',
        ]
    )
    res = agent(tools, llm=llm).run(JSON_ERR)
    assert not res.abstained
    assert "status code" in res.answer
    assert "2.7" not in res.answer
    assert 42 in res.verification["invalid_citations"]
    assert res.verification["llm_judge"] is True


def test_llm_abstain_token(tools: StebTools) -> None:
    llm = FakeListChatModel(responses=["ABSTAIN"])
    res = agent(tools, llm=llm).run(JSON_ERR)
    assert res.abstained


def test_llm_failure_falls_back_to_extractive(tools: StebTools) -> None:
    class Broken:
        model = "broken"

        async def ainvoke(self, *_: Any, **__: Any) -> Any:
            raise ConnectionError("no network")

    a = agent(tools, llm=Broken())
    res = a.run(JSON_ERR)
    assert not res.abstained and "[#1]" in res.answer
    assert a.llm_error and "no network" in a.llm_error


def test_in_process_backend_serializes_calls(tools: StebTools) -> None:
    backend = InProcessBackend(tools)

    async def both() -> list[dict[str, Any]]:
        return list(
            await asyncio.gather(
                backend.search_past_errors(JSON_ERR, k=1), backend.search_knowledge_base("yaml")
            )
        )

    a, b = asyncio.run(both())
    assert a["results"] and "results" in b


def test_one_agent_answers_several_questions_in_a_row(tmp_path) -> None:
    """Regression: each run() has its own event loop; the backend lock must not bind to one."""
    from steb.agent.backend import InProcessBackend
    from steb.agent.graph import StebAgent
    from steb.config import Settings
    from steb.mcp_server.tools import StebTools
    from steb.retrieval.dense import HashingEmbedder
    from steb.retrieval.hybrid import Retriever
    from steb.retrieval.rerank import OverlapReranker
    from steb.store.sqlite import Store

    store = Store(":memory:")
    settings = Settings(_env_file=None, llm_provider="fake", agent_retrieval_mode="hybrid")
    retriever = Retriever(store, HashingEmbedder(), OverlapReranker(), settings=settings)
    agent = StebAgent(
        InProcessBackend(StebTools(store, retriever, settings)), settings=settings, use_llm=False
    )
    for text in ("KeyError: 'a'", "ValueError: bad value", "TypeError: nope"):
        assert agent.run(text).abstained
