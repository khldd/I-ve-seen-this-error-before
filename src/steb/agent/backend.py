"""How the agent reaches steb's tools: in-process, or through the MCP server.

Both backends expose the same async methods and return the same dictionaries (produced by
:class:`steb.mcp_server.tools.StebTools`), so the agent graph does not know which one it uses.

* :class:`InProcessBackend` calls the tool functions directly (fast; used by default).
* :class:`MCPBackend` starts ``steb-mcp`` over stdio and calls the tools through
  ``langchain-mcp-adapters`` - the same path a coding agent uses (requirement R2/R3).
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from typing import Any, Protocol

from steb.mcp_server.tools import StebTools

__all__ = ["ToolBackend", "InProcessBackend", "MCPBackend", "parse_tool_output"]


class ToolBackend(Protocol):
    """The tools the agent needs."""

    name: str

    async def search_past_errors(self, error_text: str, **kwargs: Any) -> dict[str, Any]:
        """Search the personal memory."""
        ...

    async def search_knowledge_base(self, error_text: str, **kwargs: Any) -> dict[str, Any]:
        """Search the external knowledge base."""
        ...

    async def get_fix(self, record_id: int) -> dict[str, Any]:
        """Fetch a record with its fixes."""
        ...


class InProcessBackend:
    """Call :class:`StebTools` directly (in a worker thread, so the event loop stays free).

    Calls are serialized with a thread lock: the store's SQLite connection and the dense index
    cache are shared and not meant for concurrent use. A thread lock (not an ``asyncio.Lock``)
    works across event loops, so the same backend can serve several ``agent.run()`` calls, each
    with its own loop, and several web sessions at once.

    Args:
        tools: The tool context (default: the configured store and retriever).
    """

    name = "in-process"

    def __init__(self, tools: StebTools | None = None) -> None:
        """Create the backend."""
        self.tools = tools or StebTools()
        self._lock = threading.Lock()

    def _locked(self, fn: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            return fn(*args, **kwargs)

    async def _call(self, fn: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self._locked, fn, *args, **kwargs)

    async def search_past_errors(self, error_text: str, **kwargs: Any) -> dict[str, Any]:
        """Search the personal memory.

        Args:
            error_text: The error.
            **kwargs: Forwarded to :meth:`StebTools.search_past_errors`.

        Returns:
            The tool result.
        """
        return await self._call(self.tools.search_past_errors, error_text, **kwargs)

    async def search_knowledge_base(self, error_text: str, **kwargs: Any) -> dict[str, Any]:
        """Search the knowledge base.

        Args:
            error_text: The error.
            **kwargs: Forwarded to :meth:`StebTools.search_knowledge_base`.

        Returns:
            The tool result.
        """
        return await self._call(self.tools.search_knowledge_base, error_text, **kwargs)

    async def get_fix(self, record_id: int) -> dict[str, Any]:
        """Fetch a record with its fixes.

        Args:
            record_id: Record id.

        Returns:
            The tool result.
        """
        return await self._call(self.tools.get_fix, record_id)


def parse_tool_output(result: Any) -> dict[str, Any]:
    """Turn the output of a LangChain MCP tool call back into a dictionary.

    Args:
        result: A string, a list of content blocks, or a dict.

    Returns:
        The decoded JSON object (``{"error": ...}`` if it can't be decoded).
    """
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        texts = [b.get("text", "") if isinstance(b, dict) else str(b) for b in result]
        result = "".join(texts)
    try:
        value = json.loads(str(result))
    except json.JSONDecodeError:
        return {"error": str(result)[:500]}
    return value if isinstance(value, dict) else {"result": value}


class MCPBackend:
    """Use the steb MCP server through ``langchain-mcp-adapters``.

    Args:
        command: Executable that starts the server (default: this Python interpreter).
        args: Its arguments (default: ``-m steb.mcp_server``).
        env: Extra environment variables for the server process.
    """

    name = "mcp"

    def __init__(
        self,
        command: str | None = None,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        """Remember how to start the server; tools are loaded on first use."""
        self.command = command or sys.executable
        self.args = args if args is not None else ["-m", "steb.mcp_server"]
        self.env = env
        self._tools: dict[str, Any] | None = None
        self._client: Any = None

    async def _load(self) -> dict[str, Any]:
        if self._tools is None:
            import os

            from langchain_mcp_adapters.client import MultiServerMCPClient

            env = {**os.environ, **(self.env or {})}
            self._client = MultiServerMCPClient(
                {
                    "steb": {
                        "transport": "stdio",
                        "command": self.command,
                        "args": self.args,
                        "env": env,
                    }
                }
            )
            tools = await self._client.get_tools()
            self._tools = {t.name: t for t in tools}
        return self._tools

    async def tool_names(self) -> list[str]:
        """Names of the tools the server offers.

        Returns:
            Tool names.
        """
        return sorted(await self._load())

    async def call(self, name: str, **kwargs: Any) -> dict[str, Any]:
        """Call any steb MCP tool by name.

        Args:
            name: Tool name.
            **kwargs: Tool arguments (``None`` values are dropped).

        Returns:
            The decoded tool result.
        """
        tools = await self._load()
        args = {k: v for k, v in kwargs.items() if v is not None}
        try:
            out = await tools[name].ainvoke(args)
        except Exception as exc:  # tool errors come back as exceptions
            return {"error": f"{type(exc).__name__}: {exc}"}
        return parse_tool_output(out)

    async def search_past_errors(self, error_text: str, **kwargs: Any) -> dict[str, Any]:
        """Search the personal memory via MCP.

        Args:
            error_text: The error.
            **kwargs: Tool arguments.

        Returns:
            The tool result.
        """
        return await self.call("search_past_errors", error_text=error_text, **kwargs)

    async def search_knowledge_base(self, error_text: str, **kwargs: Any) -> dict[str, Any]:
        """Search the knowledge base via MCP.

        Args:
            error_text: The error.
            **kwargs: Tool arguments.

        Returns:
            The tool result.
        """
        return await self.call("search_knowledge_base", error_text=error_text, **kwargs)

    async def get_fix(self, record_id: int) -> dict[str, Any]:
        """Fetch a record via MCP.

        Args:
            record_id: Record id.

        Returns:
            The tool result.
        """
        return await self.call("get_fix", record_id=record_id)
