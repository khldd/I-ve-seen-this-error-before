"""The steb agent: a corrective-RAG LangGraph ``StateGraph`` with cited, verified answers.

::

    START -> parse_error -> exact_match_lookup
               exact hit -> generate_with_citations
               miss      -> hybrid_retrieve -> grade_relevance
                              strong            -> generate_with_citations
                              weak, loops left  -> rewrite_query -> hybrid_retrieve
                              weak, no loops    -> abstain
             generate_with_citations -> verify_citations
               verified               -> END
               nothing supported      -> abstain -> END

* **exact_match_lookup** asks the memory for records with the same fingerprint.
* **hybrid_retrieve** searches the personal memory and the knowledge base (both through the
  tool backend, in-process or MCP) and merges the hits.
* **grade_relevance** compares the best hit's confidence (exact match, reranker probability or
  cosine similarity) with ``RELEVANCE_THRESHOLD``.
* **rewrite_query** reformulates the query (LLM, or a deterministic rewrite without one) and
  drops user filters; the number of loops is bounded by ``AGENT_MAX_CORRECTIVE_LOOPS``.
* **generate_with_citations** writes the answer with ``[#id]`` citations (LLM, or an extractive
  template without one).
* **verify_citations** checks every sentence against its cited source (see
  :mod:`steb.agent.citations`) and removes unsupported claims.
* **abstain** says honestly that nothing relevant was found.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from steb.agent.backend import InProcessBackend, ToolBackend
from steb.agent.citations import extract_citations, source_text, split_claims, verify_answer
from steb.agent.llm import LLMUnavailableError, get_chat_model
from steb.agent.prompts import (
    ABSTAIN_TOKEN,
    SYSTEM_PROMPT,
    answer_prompt,
    judge_prompt,
    rewrite_prompt,
)
from steb.config import Settings, get_settings
from steb.ingest.normalize import message_template
from steb.retrieval.text import analyze_query

__all__ = ["AgentState", "AgentAnswer", "StebAgent", "build_graph", "ask"]


class AgentState(TypedDict, total=False):
    """State flowing through the graph."""

    error_text: str
    packages: dict[str, str]
    project: str | None
    query: str
    exception_type: str
    headline: str
    template: str
    fingerprint: str
    exact_hits: list[dict[str, Any]]
    hits: list[dict[str, Any]]
    strong: bool
    iterations: int
    draft: str
    answer: str
    citations: list[int]
    verification: dict[str, Any]
    abstained: bool
    abstain_reason: str
    trace: list[str]
    llm_used: bool


@dataclass
class AgentAnswer:
    """The agent's final output.

    Attributes:
        answer: Answer text with ``[#id]`` citations (or the abstention message).
        abstained: True if the agent found nothing it could stand behind.
        citations: Cited sources (record id, label, url, commit, source).
        hits: Sources that were shown to the generator.
        verification: Verification report.
        trace: One line per graph step.
        iterations: Corrective loops used.
        backend: ``in-process`` or ``mcp``.
        llm: Provider / model, or ``extractive``.
        latency_s: Wall-clock time.
    """

    answer: str
    abstained: bool
    citations: list[dict[str, Any]] = field(default_factory=list)
    hits: list[dict[str, Any]] = field(default_factory=list)
    verification: dict[str, Any] = field(default_factory=dict)
    trace: list[str] = field(default_factory=list)
    iterations: int = 0
    backend: str = ""
    llm: str = ""
    latency_s: float = 0.0


def _merge_hits(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    best: dict[int, dict[str, Any]] = {}
    for group in groups:
        for h in group:
            rid = h["record_id"]
            if rid not in best or h.get("confidence", 0) > best[rid].get("confidence", 0):
                best[rid] = h
    return sorted(
        best.values(),
        key=lambda h: (
            not h.get("exact_match"),
            -float(h.get("confidence", 0)),
            h.get("source") != "captured",
            h["record_id"],
        ),
    )


def _text_of(message: Any) -> str:
    content = getattr(message, "content", message)
    if isinstance(content, list):
        return "".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
    return str(content)


def _times(n: Any) -> str:
    return "once" if n == 1 else f"{n} times"


def extractive_answer(hits: list[dict[str, Any]]) -> str:
    """Build a cited answer from the hits without an LLM.

    Args:
        hits: Sources, best first.

    Returns:
        The answer text.
    """
    sentences: list[str] = []
    for h in hits[:3]:
        rid = h["record_id"]
        cite = f"[#{rid}]"
        if h.get("source") == "captured":
            where = f" in project {h['project']}" if h.get("project") else ""
            sentences.append(
                f"You hit this error before{where}: {h.get('headline')}, seen "
                f"{_times(h.get('occurrence_count'))}, last on {str(h.get('last_seen'))[:10]} "
                f"{cite}."
            )
            fixes = h.get("fixes") or []
            if fixes:
                f = fixes[-1]
                how = []
                if f.get("commit"):
                    how.append(f"commit {str(f['commit'])[:10]}")
                if f.get("note"):
                    how.append(f'note: "{f["note"]}"')
                if f.get("url"):
                    how.append(f"see {f['url']}")
                sentences.append(f"You fixed it on {f.get('date')} with {', '.join(how)} {cite}.")
            else:
                sentences.append(f"No fix was recorded for that error yet {cite}.")
        else:
            label = {"stackoverflow": "A Stack Overflow answer", "github": "A GitHub issue"}.get(
                str(h.get("source")), "A knowledge-base entry"
            )
            title = f" ({h['title']})" if h.get("title") else ""
            solution = " ".join(str(h.get("solution") or "").split())[:300]
            if solution:
                sentences.append(f"{label}{title} for a similar error says: {solution} {cite}.")
            else:
                sentences.append(
                    f"{label}{title} discusses a similar error: {h.get('url')} {cite}."
                )
        if h.get("version_check") == "mismatch":
            notes = "; ".join(h.get("version_notes") or [])
            sentences.append(
                f"Careful: that fix was recorded with different package versions ({notes}) {cite}."
            )
    return " ".join(sentences)


class StebAgent:
    """Builds and runs the LangGraph agent.

    Args:
        backend: Tool backend (default: in-process).
        settings: Settings (thresholds, loops, LLM provider).
        llm: A LangChain chat model; ``None`` uses the configured provider (``fake`` -> none).
        use_llm: Set to False to force the extractive, LLM-free mode.
    """

    def __init__(
        self,
        backend: ToolBackend | None = None,
        settings: Settings | None = None,
        llm: Any | None = None,
        *,
        use_llm: bool = True,
    ) -> None:
        """Create the agent and compile its graph."""
        self.settings = settings or get_settings()
        self.backend = backend or InProcessBackend()
        self.llm_error: str | None = None
        if llm is None and use_llm:
            try:
                llm = get_chat_model(self.settings)
            except LLMUnavailableError as exc:
                self.llm_error = str(exc)
                llm = None
        self.llm = llm if use_llm else None
        self.graph = build_graph(self)

    @property
    def llm_label(self) -> str:
        """Provider/model in use, or ``extractive``."""
        if self.llm is None:
            return "extractive"
        name = getattr(self.llm, "model", None) or getattr(self.llm, "model_name", None) or ""
        return f"{self.settings.llm_provider}:{name}"

    # ------------------------------------------------------------------ nodes

    async def parse_error(self, state: AgentState) -> AgentState:
        """Parse and fingerprint the error."""
        q = analyze_query(state["error_text"])
        headline = q.parsed.headline or state["error_text"].strip().splitlines()[-1][:200]
        return {
            "query": state["error_text"],
            "exception_type": q.parsed.exception_type,
            "headline": headline,
            "template": message_template(q.parsed.message),
            "fingerprint": q.fingerprint,
            "iterations": 0,
            "trace": [f"parse_error: {headline[:100]} (fingerprint {q.fingerprint})"],
        }

    async def exact_match_lookup(self, state: AgentState) -> AgentState:
        """Look for records with the same fingerprint in the personal memory."""
        res = await self.backend.search_past_errors(
            state["error_text"], k=3, mode="exact", packages=state.get("packages") or None
        )
        hits = [h for h in res.get("results", []) if h.get("exact_match")]
        note = f"exact_match_lookup: {len(hits)} exact match(es)"
        if hits:
            note += " -> " + ", ".join(h["citation"] for h in hits)
        return {
            "exact_hits": hits,
            "hits": hits,
            "strong": bool(hits),
            "trace": [*state["trace"], note],
        }

    async def hybrid_retrieve(self, state: AgentState) -> AgentState:
        """Search memory and knowledge base with the current query."""
        loops = state.get("iterations", 0)
        project = state.get("project") if loops == 0 else None
        mode = self.settings.agent_retrieval_mode
        packages = state.get("packages") or None
        memory, kb = await asyncio.gather(
            self.backend.search_past_errors(
                state["query"], k=5, mode=mode, project=project, packages=packages
            ),
            self.backend.search_knowledge_base(state["query"], k=5, mode=mode, packages=packages),
        )
        hits = _merge_hits(
            state.get("exact_hits", []), memory.get("results", []), kb.get("results", [])
        )
        top = ", ".join(f"{h['citation']} ({h['confidence']:.2f})" for h in hits[:3]) or "nothing"
        return {"hits": hits, "trace": [*state["trace"], f"hybrid_retrieve[{loops}]: {top}"]}

    async def grade_relevance(self, state: AgentState) -> AgentState:
        """Decide whether retrieval found something relevant."""
        threshold = self.settings.relevance_threshold
        strong = [h for h in state.get("hits", []) if h.get("confidence", 0) >= threshold]
        verdict = "strong" if strong else "weak"
        return {
            "strong": bool(strong),
            "hits": strong or state.get("hits", []),
            "trace": [*state["trace"], f"grade_relevance: {verdict} (threshold {threshold})"],
        }

    async def rewrite_query(self, state: AgentState) -> AgentState:
        """Reformulate the query for another retrieval round."""
        loops = state.get("iterations", 0) + 1
        query = ""
        if self.llm is not None:
            try:
                msg = await self.llm.ainvoke(
                    [HumanMessage(rewrite_prompt(state["error_text"], state["query"]))]
                )
                query = _text_of(msg).strip().splitlines()[0][:300] if _text_of(msg) else ""
            except Exception as exc:  # network / quota: fall back to the deterministic rewrite
                self.llm_error = f"{type(exc).__name__}: {exc}"
        if not query:
            exc_type = state.get("exception_type", "")
            if loops == 1:
                query = f"{exc_type}: {state.get('template', '')}".strip(": ")
            else:
                words = re.findall(r"[A-Za-z_]{3,}", state.get("template", ""))
                query = " ".join([exc_type, *words[:8]]).strip()
            query = query or state.get("headline", state["error_text"])
        return {
            "query": query,
            "iterations": loops,
            "trace": [*state["trace"], f"rewrite_query[{loops}]: {query[:120]}"],
        }

    async def generate_with_citations(self, state: AgentState) -> AgentState:
        """Write the cited answer."""
        hits = state.get("hits", [])[: self.settings.agent_context_hits]
        if self.llm is not None:
            try:
                msg = await self.llm.ainvoke(
                    [
                        SystemMessage(SYSTEM_PROMPT),
                        HumanMessage(answer_prompt(state["error_text"], hits)),
                    ]
                )
                draft = _text_of(msg).strip()
                note = (
                    f"generate_with_citations: LLM answer, {len(extract_citations(draft))} cite(s)"
                )
                return {
                    "draft": draft,
                    "hits": hits,
                    "llm_used": True,
                    "trace": [*state["trace"], note],
                }
            except Exception as exc:
                self.llm_error = f"{type(exc).__name__}: {exc}"
        draft = extractive_answer(hits)
        note = "generate_with_citations: extractive answer" + (
            f" (LLM unavailable: {self.llm_error[:80]})" if self.llm_error else ""
        )
        return {"draft": draft, "hits": hits, "llm_used": False, "trace": [*state["trace"], note]}

    async def verify_citations(self, state: AgentState) -> AgentState:
        """Check every sentence against its cited source; drop unsupported claims."""
        draft = state.get("draft", "")
        if draft.strip().upper().startswith(ABSTAIN_TOKEN):
            return {
                "abstained": True,
                "abstain_reason": "the model found no relevant source",
                "trace": [*state["trace"], "verify_citations: model abstained"],
            }
        sources = {h["record_id"]: h for h in state.get("hits", [])}
        judge = await self._judge(draft, sources) if state.get("llm_used") else None
        v = verify_answer(draft, sources, judge)
        report = {
            "kept": v.kept,
            "dropped": v.dropped,
            "repaired": v.repaired,
            "invalid_citations": v.invalid_citations,
            "citation_precision": v.citation_precision,
            "supported_claims": v.supported_claims,
            "total_claims": v.total_claims,
            "llm_judge": judge is not None,
        }
        note = (
            f"verify_citations: {v.supported_claims}/{v.total_claims} claims supported, "
            f"{len(v.dropped)} dropped, {len(v.invalid_citations)} invalid id(s)"
        )
        if not v.ok:
            return {
                "abstained": True,
                "verification": report,
                "abstain_reason": "no claim survived citation verification",
                "trace": [*state["trace"], note],
            }
        return {
            "answer": v.answer,
            "citations": v.citations,
            "verification": report,
            "abstained": False,
            "trace": [*state["trace"], note],
        }

    async def _judge(
        self, draft: str, sources: dict[int, dict[str, Any]]
    ) -> dict[int, bool] | None:
        if self.llm is None or not self.settings.verify_with_llm:
            return None
        claims = []
        for i, sentence in enumerate(split_claims(draft)):
            ids = [c for c in extract_citations(sentence) if c in sources]
            if ids:
                claims.append((i, sentence, "\n".join(source_text(sources[c]) for c in ids)))
        if not claims:
            return None
        try:
            msg = await self.llm.ainvoke([HumanMessage(judge_prompt(claims))])
            text = _text_of(msg)
            m = re.search(r"\{.*\}", text, re.DOTALL)
            data = json.loads(m.group(0)) if m else {}
            return {int(k): bool(v) for k, v in data.items() if str(k).isdigit()}
        except Exception as exc:
            self.llm_error = f"{type(exc).__name__}: {exc}"
            return None

    async def abstain(self, state: AgentState) -> AgentState:
        """Say honestly that nothing relevant was found."""
        reason = state.get("abstain_reason") or "no sufficiently similar error in memory or KB"
        near = [h for h in state.get("hits", [])[:2]]
        text = (
            "I haven't seen this error before, and I found nothing in your memory or the "
            "knowledge base that I can stand behind."
        )
        if near:
            refs = ", ".join(f"{h['citation']} ({h.get('headline', '')[:60]})" for h in near)
            text += f" Closest (low-confidence) matches: {refs}."
        text += " Once you fix it, run `steb fix <id>` so I remember next time."
        return {
            "answer": text,
            "abstained": True,
            "citations": [],
            "trace": [*state["trace"], f"abstain: {reason}"],
        }

    # ------------------------------------------------------------------ routing

    def route_after_exact(self, state: AgentState) -> Literal["generate", "retrieve"]:
        """Exact hit -> generate, else retrieve."""
        return "generate" if state.get("exact_hits") else "retrieve"

    def route_after_grade(self, state: AgentState) -> Literal["generate", "rewrite", "abstain"]:
        """Strong -> generate; weak -> rewrite while loops remain, else abstain."""
        if state.get("strong"):
            return "generate"
        if state.get("iterations", 0) < self.settings.agent_max_corrective_loops:
            return "rewrite"
        return "abstain"

    def route_after_verify(self, state: AgentState) -> Literal["done", "abstain"]:
        """Verified -> done, else abstain."""
        return "abstain" if state.get("abstained") else "done"

    # ------------------------------------------------------------------ running

    async def arun(
        self,
        error_text: str,
        *,
        packages: dict[str, str] | None = None,
        project: str | None = None,
    ) -> AgentAnswer:
        """Answer an error.

        Args:
            error_text: The error (traceback or message).
            packages: The caller's package versions (version-aware answers).
            project: Restrict the first retrieval round to this project.

        Returns:
            The :class:`AgentAnswer`.
        """
        start = time.perf_counter()
        state: AgentState = {
            "error_text": error_text,
            "packages": packages or {},
            "project": project,
        }
        final = await self.graph.ainvoke(state, {"recursion_limit": 50})
        hits = final.get("hits", [])
        by_id = {h["record_id"]: h for h in hits}
        cites = []
        for rid in final.get("citations", []):
            h = by_id.get(rid, {})
            last_fix = (h.get("fixes") or [{}])[-1]
            cites.append(
                {
                    "record_id": rid,
                    "citation": f"record #{rid}",
                    "source": h.get("source"),
                    "url": h.get("url") or last_fix.get("url"),
                    "commit": last_fix.get("commit"),
                    "headline": h.get("headline"),
                }
            )
        return AgentAnswer(
            answer=final.get("answer", ""),
            abstained=bool(final.get("abstained")),
            citations=cites,
            hits=hits,
            verification=final.get("verification", {}),
            trace=final.get("trace", []),
            iterations=final.get("iterations", 0),
            backend=self.backend.name,
            llm=self.llm_label if final.get("llm_used") else "extractive",
            latency_s=round(time.perf_counter() - start, 3),
        )

    def run(self, error_text: str, **kwargs: Any) -> AgentAnswer:
        """Synchronous wrapper around :meth:`arun`.

        Args:
            error_text: The error.
            **kwargs: Forwarded to :meth:`arun`.

        Returns:
            The :class:`AgentAnswer`.
        """
        return asyncio.run(self.arun(error_text, **kwargs))


def build_graph(agent: StebAgent) -> Any:
    """Assemble and compile the LangGraph ``StateGraph`` for an agent.

    Args:
        agent: Provides the node functions and routing.

    Returns:
        The compiled graph.
    """
    g = StateGraph(AgentState)
    g.add_node("parse_error", agent.parse_error)
    g.add_node("exact_match_lookup", agent.exact_match_lookup)
    g.add_node("hybrid_retrieve", agent.hybrid_retrieve)
    g.add_node("grade_relevance", agent.grade_relevance)
    g.add_node("rewrite_query", agent.rewrite_query)
    g.add_node("generate_with_citations", agent.generate_with_citations)
    g.add_node("verify_citations", agent.verify_citations)
    g.add_node("abstain", agent.abstain)

    g.add_edge(START, "parse_error")
    g.add_edge("parse_error", "exact_match_lookup")
    g.add_conditional_edges(
        "exact_match_lookup",
        agent.route_after_exact,
        {"generate": "generate_with_citations", "retrieve": "hybrid_retrieve"},
    )
    g.add_edge("hybrid_retrieve", "grade_relevance")
    g.add_conditional_edges(
        "grade_relevance",
        agent.route_after_grade,
        {"generate": "generate_with_citations", "rewrite": "rewrite_query", "abstain": "abstain"},
    )
    g.add_edge("rewrite_query", "hybrid_retrieve")
    g.add_edge("generate_with_citations", "verify_citations")
    g.add_conditional_edges(
        "verify_citations", agent.route_after_verify, {"done": END, "abstain": "abstain"}
    )
    g.add_edge("abstain", END)
    return g.compile()


def ask(error_text: str, **kwargs: Any) -> AgentAnswer:
    """Answer an error with the default agent (in-process tools, configured LLM).

    Args:
        error_text: The error.
        **kwargs: Forwarded to :meth:`StebAgent.arun`.

    Returns:
        The :class:`AgentAnswer`.
    """
    return StebAgent().run(error_text, **kwargs)
