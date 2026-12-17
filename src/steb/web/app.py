"""steb web interface (requirement R5), built with Streamlit.

Four pages, all reading the same SQLite memory as the CLI and the MCP server:

* **Ask**: paste an error, the LangGraph agent answers with citations (or abstains);
* **Memory**: browse captured errors and knowledge-base documents with filters, a timeline of
  occurrences and the details / fixes of a record;
* **Search**: raw hybrid retrieval with per-retriever ranks and scores, for inspection;
* **Benchmarks**: the results files of ``eval/results/`` (retrieval, fine-tuning, generation).

Run from the repository root::

    uv run streamlit run src/steb/web/app.py
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import streamlit as st

from steb.capture.service import open_store
from steb.config import get_settings
from steb.mcp_server.tools import StebTools
from steb.store.models import Source, Status
from steb.store.sqlite import Store

ROOT = Path(__file__).resolve().parents[3]
RESULTS = ROOT / "eval" / "results"

st.set_page_config(page_title="steb - seen this error before", page_icon="🐞", layout="wide")


@st.cache_resource
def get_tools() -> StebTools:
    """Open the store once per server process and share the tool layer (and its models)."""
    return StebTools(open_store())


def store() -> Store:
    """The shared store."""
    return get_tools().store


# ---------------------------------------------------------------------------------- pages


def page_ask() -> None:
    """Ask page: the agent's cited answer."""
    st.header("Ask steb")
    st.caption("Paste an error. steb looks in your memory first, then in the knowledge base.")
    text = st.text_area(
        "Error text", height=220, placeholder="Traceback (most recent call last): ..."
    )
    col1, col2 = st.columns([1, 4])
    use_llm = col2.toggle("Use the LLM (off: extractive answer)", value=True)
    if not col1.button("Ask", type="primary") or not text.strip():
        return
    from steb.agent.backend import InProcessBackend
    from steb.agent.graph import StebAgent

    with st.spinner("Retrieving, grading, answering, verifying citations..."):
        agent = StebAgent(InProcessBackend(get_tools()), use_llm=use_llm)
        result = agent.run(text)
    if result.abstained:
        st.warning(result.answer)
    else:
        st.success(result.answer)
    if result.citations:
        st.subheader("Sources")
        for c in result.citations:
            bits = [f"**[#{c['record_id']}]** {c.get('headline') or ''}"]
            if c.get("commit"):
                bits.append(f"commit `{c['commit'][:10]}`")
            if c.get("url"):
                bits.append(c["url"])
            st.markdown(" · ".join(bits))
    with st.expander("Agent trace"):
        st.write(
            f"{result.backend} · {result.llm} · {result.latency_s}s · loops {result.iterations}"
        )
        for line in result.trace:
            st.text(line)
        if result.verification:
            st.json(result.verification)
        if agent.llm_error:
            st.error(f"LLM: {agent.llm_error}")


def page_memory() -> None:
    """Memory page: filters, timeline and record details."""
    st.header("Memory")
    s = store()
    projects = sorted({r.project for r in s.iter_records() if r.project})
    languages = sorted({r.language for r in s.iter_records()})
    c1, c2, c3, c4 = st.columns(4)
    source = c1.selectbox("Source", ["all", *[x.value for x in Source]])
    status = c2.selectbox("Status", ["all", *[x.value for x in Status]])
    project = c3.selectbox("Project", ["all", *projects])
    language = c4.selectbox("Language", ["all", *languages])
    query = st.text_input("Filter by text (exception, message, title)")
    filters = {
        "source": None if source == "all" else source,
        "status": None if status == "all" else status,
        "project": None if project == "all" else project,
        "language": None if language == "all" else language,
    }
    records = s.list_records(limit=None, **filters)
    if query:
        q = query.lower()
        records = [r for r in records if q in f"{r.headline} {r.title or ''}".lower()]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Records", len(records))
    m2.metric("Resolved", sum(r.status == Status.RESOLVED for r in records))
    m3.metric("Occurrences", sum(r.occurrence_count for r in records))
    m4.metric("Exception types", len({r.exception_type for r in records}))

    captured = [r for r in records if r.source == Source.CAPTURED]
    if captured:
        st.subheader("Timeline (errors captured per day)")
        days = Counter(o.timestamp[:10] for r in captured for o in s.occurrences_for(r.id))
        st.bar_chart({"errors": dict(sorted(days.items()))})
        st.subheader("Most frequent exception types")
        st.bar_chart(dict(Counter(r.exception_type for r in captured).most_common(10)))

    st.subheader("Records")
    rows = [
        {
            "id": r.id,
            "source": str(r.source),
            "status": str(r.status),
            "seen": r.occurrence_count,
            "last seen": r.last_seen[:10],
            "project": r.project,
            "headline": r.headline[:100],
        }
        for r in records[:500]
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)
    if not records:
        return
    choice = st.selectbox("Details of record", [r.id for r in records[:500]])
    rec = s.get(int(choice))
    if rec is None:
        return
    st.markdown(f"### #{rec.id} · {rec.headline}")
    st.write(
        f"{rec.source} · {rec.status} · seen {rec.occurrence_count}x · "
        f"first {rec.first_seen[:10]} · last {rec.last_seen[:10]} · fingerprint `{rec.fingerprint}`"
    )
    if rec.packages:
        st.write("Packages: " + ", ".join(f"{k} {v}" for k, v in rec.packages.items()))
    if rec.url:
        st.write(rec.url)
    st.code(rec.raw_text, language="text")
    if rec.solution:
        st.markdown("**Solution**")
        st.markdown(rec.solution)
    for f in rec.fixes:
        st.markdown(
            f"**Fix** ({f.created_at[:10]}): {f.note or ''} "
            + (f"commit `{f.commit_sha[:10]}` " if f.commit_sha else "")
            + (f.url or "")
        )
        if f.diff:
            st.code(f.diff, language="diff")
    if rec.occurrences:
        st.markdown("**Occurrences**")
        st.dataframe(
            [
                {
                    "when": o.timestamp,
                    "command": o.command,
                    "branch": o.git_branch,
                    "commit": (o.git_commit or "")[:10],
                    "exit": o.exit_code,
                }
                for o in rec.occurrences
            ],
            hide_index=True,
        )


def page_search() -> None:
    """Search page: raw retrieval results with scores."""
    st.header("Search (retrieval only)")
    text = st.text_area("Error text", height=160)
    c1, c2, c3 = st.columns(3)
    mode = c1.selectbox("Mode", ["hybrid", "hybrid_rerank", "bm25", "dense", "exact"])
    k = c2.slider("Results", 1, 20, 5)
    scope = c3.selectbox("Scope", ["memory", "knowledge base"])
    if not st.button("Search", type="primary") or not text.strip():
        return
    tools = get_tools()
    if scope == "memory":
        out = tools.search_past_errors(text, k=k, mode=mode)
    else:
        out = tools.search_knowledge_base(text, k=k, mode=mode)
    for hit in out["results"]:
        with st.container(border=True):
            st.markdown(f"**#{hit.get('record_id')}** · {hit.get('headline', '')}")
            st.json({k: v for k, v in hit.items() if k not in ("raw_text",)}, expanded=False)


def _load_results() -> list[tuple[Path, dict]]:
    """Read every results file, newest first."""
    files = sorted(RESULTS.glob("*.json"), key=lambda p: p.name, reverse=True)
    out = []
    for path in files:
        try:
            out.append((path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def _retrieval_table(payload: dict) -> list[dict]:
    rows = []
    for r in payload.get("results", []):
        o = r["overall"]
        rows.append(
            {
                "config": r["config"],
                "R@1": o.get("recall@1"),
                "R@3": o.get("recall@3"),
                "R@5": o.get("recall@5"),
                "R@10": o.get("recall@10"),
                "MRR": o.get("mrr"),
                "median ms": r["latency_ms"]["median"],
            }
        )
    return rows


def page_benchmarks() -> None:
    """Benchmark dashboard: tables and charts from ``eval/results``."""
    st.header("Benchmarks")
    st.caption("Every number below is read from a results file in eval/results/.")
    results = _load_results()
    if not results:
        st.info("No results yet. Run eval/scripts/run_retrieval.py.")
        return
    labels = [f"{p.name}" for p, _ in results]
    choice = st.selectbox("Results file", labels)
    path, payload = results[labels.index(choice)]
    git = payload.get("git", {})
    st.write(f"commit `{(git.get('commit') or '?')[:10]}` · dirty: {git.get('dirty')}")
    kind = payload.get("benchmark")
    if kind == "retrieval":
        st.json(payload.get("config", {}), expanded=False)
        table = _retrieval_table(payload)
        st.dataframe(table, hide_index=True, use_container_width=True)
        st.bar_chart({row["config"]: row["MRR"] for row in table})
        configs = [r["config"] for r in payload["results"]]
        pick = st.selectbox("Per category", configs)
        res = payload["results"][configs.index(pick)]
        st.dataframe(
            [{"category": c, **m} for c, m in res["per_category"].items()], hide_index=True
        )
        st.write("Unanswerable queries:", res.get("unanswerable"))
    elif kind == "finetune_comparison":
        rows = []
        for label in ("base", "finetuned"):
            for row in _retrieval_table(payload[label]):
                rows.append({"model": label, **row})
        st.dataframe(rows, hide_index=True, use_container_width=True)
        st.json(
            {"training": payload.get("training"), "split": payload.get("split")}, expanded=False
        )
    else:
        st.json(payload, expanded=False)


def main() -> None:
    """Render the sidebar and the selected page."""
    settings = get_settings()
    st.sidebar.title("🐞 steb")
    st.sidebar.caption("seen this error before")
    page = st.sidebar.radio("Page", ["Ask", "Memory", "Search", "Benchmarks"])
    st.sidebar.divider()
    st.sidebar.write(f"Memory: `{settings.db_path}`")
    st.sidebar.write(f"LLM: `{settings.llm_provider}`")
    {"Ask": page_ask, "Memory": page_memory, "Search": page_search, "Benchmarks": page_benchmarks}[
        page
    ]()


main()
