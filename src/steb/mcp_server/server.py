"""The steb MCP server (FastMCP, stdio transport).

Start it with ``steb-mcp`` (or ``python -m steb.mcp_server``) and register it in an MCP client
such as Claude Code, Claude Desktop or VS Code. All tools delegate to
:class:`steb.mcp_server.tools.StebTools`; nothing is printed to stdout except MCP messages.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from steb.mcp_server.tools import StebTools

__all__ = ["mcp", "main", "tools"]

INSTRUCTIONS = """steb is the developer's personal error memory ("seen this error before").
When a command fails or you see a stack trace, call `search_past_errors` with the full error
output BEFORE trying to fix it: if the developer fixed the same error before, the result shows
when, where and how (commit, diff, note). Use `search_knowledge_base` for errors never seen
before, `ask_steb` for a cited natural-language answer, `record_error` to remember a new error,
and `link_fix` after the error is fixed so it can be recalled next time. Cite results as
"record #<id>" and include commit shas / URLs from the results."""

mcp = FastMCP("steb", instructions=INSTRUCTIONS)
tools = StebTools()


@mcp.tool()
def search_past_errors(
    error_text: str,
    k: int = 5,
    project: str | None = None,
    language: str | None = None,
    library: str | None = None,
    status: str | None = None,
    packages: dict[str, str] | None = None,
    mode: str = "hybrid",
) -> dict[str, Any]:
    """Search the developer's own past errors and how they were fixed.

    Args:
        error_text: The error output or stack trace (secrets are redacted before use).
        k: Number of results (default 5).
        project: Only errors from this project.
        language: Only this language (python, javascript, unknown).
        library: Only errors involving this library (e.g. pandas).
        status: "resolved" (has a fix) or "unresolved".
        packages: Current package versions, e.g. {"pandas": "2.2.3"}, for version-aware ranking.
        mode: exact, bm25, dense, hybrid (default) or hybrid_rerank.
    """
    return tools.search_past_errors(
        error_text, k, project, language, library, status, packages, mode
    )


@mcp.tool()
def search_knowledge_base(
    error_text: str,
    k: int = 5,
    language: str | None = None,
    library: str | None = None,
    packages: dict[str, str] | None = None,
    mode: str = "hybrid",
) -> dict[str, Any]:
    """Search external solutions (Stack Overflow answers, GitHub issues with fixes).

    Args:
        error_text: The error output or stack trace.
        k: Number of results (default 5).
        language: Only this language.
        library: Only entries about this library.
        packages: Current package versions, for version-aware ranking.
        mode: exact, bm25, dense, hybrid (default) or hybrid_rerank.
    """
    return tools.search_knowledge_base(error_text, k, language, library, packages, mode)


@mcp.tool()
def get_fix(record_id: int) -> dict[str, Any]:
    """Get a record with its fixes (commit, diff, note, URL), occurrences and context.

    Args:
        record_id: The record id (from a search result's record_id).
    """
    return tools.get_fix(record_id)


@mcp.tool()
def record_error(
    error_text: str,
    command: str | None = None,
    cwd: str | None = None,
    project: str | None = None,
    exit_code: int | None = None,
) -> dict[str, Any]:
    """Remember an error. A repeat of a known error increments its occurrence count.

    Args:
        error_text: The error output.
        command: The command that failed.
        cwd: Working directory; git branch and commit are collected from it.
        project: Project name (default: repository / directory name of cwd).
        exit_code: Exit code of the failed command.
    """
    return tools.record_error(error_text, command, cwd, project, exit_code)


@mcp.tool()
def link_fix(
    record_id: int,
    commit: str | None = None,
    note: str | None = None,
    url: str | None = None,
    cwd: str | None = None,
) -> dict[str, Any]:
    """Attach the fix of an error so it can be recalled next time (marks it resolved).

    Args:
        record_id: The record that was fixed.
        commit: Commit that fixed it (sha or HEAD); its diff is stored, redacted.
        note: One-sentence description of the fix.
        url: Link to a source (docs, issue, answer).
        cwd: Directory inside the git repository where the commit lives.
    """
    return tools.link_fix(record_id, commit, note, url, cwd)


@mcp.tool()
def list_recent_errors(
    limit: int = 10, status: str | None = None, project: str | None = None
) -> dict[str, Any]:
    """List recently seen errors.

    Args:
        limit: Maximum number of records (default 10).
        status: "resolved" or "unresolved".
        project: Only this project.
    """
    return tools.list_recent_errors(limit, status, project)


@mcp.tool()
async def ask_steb(error_text: str, packages: dict[str, str] | None = None) -> dict[str, Any]:
    """Ask steb's agent for a cited answer: how was this error fixed before?

    Runs the corrective RAG agent (exact match, hybrid retrieval, query rewriting, cited
    generation, citation verification). The answer abstains when nothing relevant is known.

    Args:
        error_text: The error output or stack trace.
        packages: Current package versions, for version-aware answers.
    """
    from steb.agent.backend import InProcessBackend
    from steb.agent.graph import StebAgent

    agent = StebAgent(InProcessBackend(tools), tools.settings)
    res = await agent.arun(error_text, packages=packages)
    return {
        "answer": res.answer,
        "abstained": res.abstained,
        "citations": res.citations,
        "verification": res.verification,
        "trace": res.trace,
    }


def warm_up() -> None:
    """Import heavy libraries and load the retrieval models before serving.

    On Windows, loading native extension DLLs (scipy / torch) for the first time while the stdio
    transport's reader thread is blocked on stdin can deadlock the process, so everything that
    imports them is loaded here, before :meth:`FastMCP.run` starts reading stdin. It also makes
    the first tool call fast.
    """
    import steb.agent.graph  # noqa: F401  (langchain / langgraph)

    retriever = tools.retriever
    embedder = retriever.dense.embedder
    if hasattr(embedder, "model"):
        _ = embedder.model
    if tools.settings.agent_retrieval_mode == "hybrid_rerank":
        reranker = retriever.reranker
        if hasattr(reranker, "score"):
            reranker.score("warm up", ["warm up"])


def main() -> None:
    """Warm up, then run the server on stdio."""
    warm_up()
    mcp.run()


if __name__ == "__main__":
    main()
