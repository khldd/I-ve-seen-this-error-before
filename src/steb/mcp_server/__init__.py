"""MCP server exposing steb's memory to coding agents (Claude Code, Claude Desktop, VS Code).

Tools: ``search_past_errors``, ``search_knowledge_base``, ``get_fix``, ``record_error``,
``link_fix``, ``list_recent_errors`` and ``ask_steb``. The tool logic lives in
:mod:`steb.mcp_server.tools`; :mod:`steb.mcp_server.server` registers it with FastMCP. Start the
server with ``steb-mcp`` or ``python -m steb.mcp_server`` (stdio transport).
"""


def main() -> None:
    """Run the MCP server on stdio (entry point ``steb-mcp``)."""
    from steb.mcp_server.server import main as _main

    _main()
