"""Run the generation benchmark (requirement R4, Phase 7) and write a results file.

The LangGraph agent answers every query of a benchmark dataset against a store built from that
dataset's corpus (by default ``zoo_hard``: the 24-bug personal memory plus the Stack Overflow
knowledge base). Because the bug zoo gives exact ground truth, most metrics need no judge:

* **abstention accuracy**: answer the answerable queries, abstain on the held-out bugs
  (reported as answer rate on answerable, abstention rate on unanswerable, and accuracy);
  ``memory_abstention_accuracy`` also accepts an answer that cites only Stack Overflow for a
  held-out bug (never claiming "you fixed this before" for an error that is not in memory);
* **citation precision**: fraction of cited *memory* records that are the right record
  (Stack Overflow citations are counted separately: they are allowed but not ground truth);
* **citation recall**: the right record is cited;
* **fix correctness**: the reference fix (the note written with ``steb fix``) is reproduced:
  token-level F1 between the answer and the reference fix, and "contains" when F1 >= 0.6;
* **groundedness**: share of answer sentences kept by the citation verifier
  (``verification`` report of the agent);
* **latency**: wall-clock seconds per answer.

With an LLM configured (``LLM_PROVIDER`` + key in ``.env``), ``--judge`` also asks the LLM to
grade fix correctness against the reference with the rubric in ``JUDGE_PROMPT`` (0/1/2); a
hand-checked sample is listed in the results for spot checks.

Usage (from the repository root)::

    uv run python eval/scripts/run_generation.py                       # extractive (no LLM)
    uv run python eval/scripts/run_generation.py --llm --judge          # with the configured LLM
    uv run python eval/scripts/run_generation.py --limit 40 --no-save   # quick check
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, median
from typing import Any

from steb.agent.backend import InProcessBackend
from steb.agent.graph import StebAgent
from steb.agent.llm import get_chat_model
from steb.config import get_settings
from steb.mcp_server.tools import StebTools
from steb.retrieval.benchmark import build_store, git_state, load_dataset

ROOT = Path(__file__).resolve().parents[2]
_WORD = re.compile(r"[a-z0-9_]+")

JUDGE_PROMPT = """You grade whether an answer gives the correct fix for a programming error.

Reference fix (what actually fixed it): {reference}

Answer to grade:
{answer}

Rubric:
2 = the answer states the reference fix (same idea, wording may differ);
1 = partially: related advice that would help but misses the key step;
0 = wrong, unrelated, or no fix given.
Reply with the single digit only."""


def token_f1(answer: str, reference: str) -> float:
    """Token-level F1 between an answer and a reference (SQuAD style).

    Args:
        answer: Generated answer.
        reference: Reference text.

    Returns:
        F1 in ``[0, 1]``.
    """
    a = _WORD.findall(answer.lower())
    r = _WORD.findall(reference.lower())
    if not a or not r:
        return 0.0
    counts: dict[str, int] = defaultdict(int)
    for w in r:
        counts[w] += 1
    common = 0
    for w in a:
        if counts[w] > 0:
            common += 1
            counts[w] -= 1
    if common == 0:
        return 0.0
    precision, recall = common / len(a), common / len(r)
    return 2 * precision * recall / (precision + recall)


def fix_f1(answer: str, reference: str) -> float:
    """Best F1 between the reference and any window of the answer of the same length.

    Answers usually say more than the fix (dates, project, citations), so plain F1 would
    penalize a correct but longer answer. Scanning windows measures whether the fix is *in* it.
    """
    words = _WORD.findall(answer.lower())
    n = max(1, len(_WORD.findall(reference.lower())))
    if len(words) <= n:
        return token_f1(answer, reference)
    return max(token_f1(" ".join(words[i : i + n]), reference) for i in range(len(words) - n + 1))


def groundedness(report: dict[str, Any]) -> float | None:
    """Share of the draft's sentences that survived citation verification."""
    if not report or "kept" not in report:
        return None
    total = report["kept"] + len(report.get("dropped", []))
    return round(report["kept"] / total, 4) if total else None


def judge(llm: Any, answer: str, reference: str) -> int | None:
    """Ask the LLM judge for a 0/1/2 grade (``None`` on failure)."""
    try:
        msg = llm.invoke(JUDGE_PROMPT.format(reference=reference, answer=answer))
    except Exception:  # noqa: BLE001 - judge failures are reported as missing grades
        return None
    text = msg.content if isinstance(msg.content, str) else str(msg.content)
    found = re.search(r"[012]", text)
    return int(found.group(0)) if found else None


def main() -> int:
    """Entry point."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--dataset", default=str(ROOT / "eval" / "datasets" / "zoo_hard"))
    ap.add_argument(
        "--llm", action="store_true", help="use the configured LLM (default: extractive)"
    )
    ap.add_argument("--judge", action="store_true", help="LLM-as-judge for fix correctness")
    ap.add_argument("--limit", type=int, help="only the first N queries")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    dataset = load_dataset(args.dataset)
    queries = dataset.queries[: args.limit] if args.limit else dataset.queries
    store, mapping = build_store(dataset)
    doc_of = {rid: sorted(docs)[0] for rid, docs in mapping.items()}
    memory_docs = {d["doc_id"] for d in dataset.corpus if d.get("source", "captured") == "captured"}
    tools = StebTools(store, settings=settings)
    tools.retriever.sync()
    agent = StebAgent(InProcessBackend(tools), settings=settings, use_llm=args.llm)
    judge_llm = get_chat_model(settings) if args.judge else None

    runs: list[dict[str, Any]] = []
    for i, q in enumerate(queries, start=1):
        start = time.perf_counter()
        result = agent.run(q["query"])
        seconds = time.perf_counter() - start
        cited = [doc_of.get(int(c["record_id"]), "?") for c in result.citations]
        cited_memory = [d for d in cited if d in memory_docs]
        relevant = list(q.get("relevant", []))
        reference = q.get("answer") or ""
        f1 = fix_f1(result.answer, reference) if relevant and not result.abstained else 0.0
        run = {
            "qid": q["qid"],
            "category": q.get("category"),
            "variant": q.get("variant"),
            "relevant": relevant,
            "abstained": result.abstained,
            "cited": cited,
            "cited_memory": cited_memory,
            "cited_kb": len(cited) - len(cited_memory),
            "fix_f1": round(f1, 4),
            "groundedness": groundedness(result.verification),
            "latency_s": round(seconds, 3),
            "iterations": result.iterations,
            "answer": result.answer[:1500],
        }
        if judge_llm is not None and relevant and not result.abstained:
            run["judge"] = judge(judge_llm, result.answer, reference)
        runs.append(run)
        if i % 25 == 0:
            print(f"{i}/{len(queries)} answered")

    answerable = [r for r in runs if r["relevant"]]
    unanswerable = [r for r in runs if not r["relevant"]]
    answered = [r for r in answerable if not r["abstained"]]
    with_mem_cites = [r for r in answered if r["cited_memory"]]

    def rate(xs: list[Any]) -> float | None:
        return round(fmean(xs), 4) if xs else None

    summary = {
        "n": len(runs),
        "n_answerable": len(answerable),
        "n_unanswerable": len(unanswerable),
        "answer_rate_answerable": rate([not r["abstained"] for r in answerable]),
        "abstention_rate_unanswerable": rate([r["abstained"] for r in unanswerable]),
        "abstention_accuracy": rate(
            [not r["abstained"] for r in answerable] + [r["abstained"] for r in unanswerable]
        ),
        # Answering a never-seen error from Stack Overflow is allowed; claiming it is in the
        # personal memory is not. This variant counts a KB-only answer as correct behaviour.
        "memory_abstention_accuracy": rate(
            [not r["abstained"] for r in answerable]
            + [r["abstained"] or not r["cited_memory"] for r in unanswerable]
        ),
        "unanswerable_answered_from_kb": rate(
            [not r["abstained"] and not r["cited_memory"] for r in unanswerable]
        ),
        "citation_precision_memory": rate(
            [
                sum(d in r["relevant"] for d in r["cited_memory"]) / len(r["cited_memory"])
                for r in with_mem_cites
            ]
        ),
        "citation_recall": rate([any(d in r["relevant"] for d in r["cited"]) for r in answerable]),
        "fix_f1_mean": rate([r["fix_f1"] for r in answerable]),
        "fix_correct_rate": rate([r["fix_f1"] >= 0.6 for r in answerable]),
        "groundedness_mean": rate(
            [r["groundedness"] for r in answered if r["groundedness"] is not None]
        ),
        "unanswerable_citing_memory": rate(
            [bool(r["cited_memory"]) for r in unanswerable if not r["abstained"]]
        ),
        "latency_s_median": round(median(r["latency_s"] for r in runs), 3),
        "latency_s_mean": round(fmean(r["latency_s"] for r in runs), 3),
    }
    graded = [r["judge"] for r in runs if r.get("judge") is not None]
    if graded:
        summary["judge_mean_0_2"] = round(fmean(graded), 4)
        summary["judge_correct_rate"] = round(fmean(g == 2 for g in graded), 4)

    by_variant: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        by_variant[str(r["variant"])].append(r)
    per_variant = {
        v: {
            "n": len(rs),
            "abstention_accuracy": rate(
                [not r["abstained"] if r["relevant"] else r["abstained"] for r in rs]
            ),
            "citation_recall": rate(
                [any(d in r["relevant"] for d in r["cited"]) for r in rs if r["relevant"]]
            ),
        }
        for v, rs in sorted(by_variant.items())
    }
    payload = {
        "benchmark": "generation",
        "dataset": dataset.name,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git": git_state(ROOT),
        "config": {
            "llm": agent.llm_label,
            "judge": settings.llm_provider if judge_llm is not None else None,
            "agent_retrieval_mode": settings.agent_retrieval_mode,
            "relevance_threshold": settings.relevance_threshold,
            "max_loops": settings.agent_max_corrective_loops,
            "embedding_model": settings.embedding_model,
            "reranker_model": settings.reranker_model,
            "n_corpus_docs": len(dataset.corpus),
        },
        "summary": summary,
        "per_variant": per_variant,
        "hand_check_sample": [r for r in runs if r["relevant"]][::15][:8],
        "runs": runs,
    }
    print(json.dumps({"config": payload["config"], "summary": summary}, indent=2))
    if not args.no_save:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = ROOT / "eval" / "results" / f"generation_{dataset.name}_{stamp}.json"
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"written to {path}")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
