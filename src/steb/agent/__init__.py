"""The LangGraph agent: corrective RAG with cited, verified answers and honest abstention.

:class:`steb.agent.graph.StebAgent` builds the ``StateGraph``; tools are reached through a
backend (:mod:`~steb.agent.backend`), in-process or through the steb MCP server;
:mod:`~steb.agent.citations` verifies every cited claim.
"""
