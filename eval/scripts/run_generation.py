"""Run the generation benchmark and prepare evaluation data for RAGAS."""

from __future__ import annotations

import asyncio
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
from steb.agent.prompts import format_sources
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


# ============================================================
# EXISTING EVALUATION METRICS
# ============================================================

def token_f1(answer: str, reference: str) -> float:
    """Calculate token-level F1 between answer and reference."""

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

    precision = common / len(a)
    recall = common / len(r)

    return 2 * precision * recall / (precision + recall)


def fix_f1(answer: str, reference: str) -> float:
    """Calculate the best F1 score across answer windows."""

    words = _WORD.findall(answer.lower())
    n = max(1, len(_WORD.findall(reference.lower())))

    if len(words) <= n:
        return token_f1(answer, reference)

    return max(
        token_f1(" ".join(words[i:i + n]), reference)
        for i in range(len(words) - n + 1)
    )


def groundedness(report: dict[str, Any]) -> float | None:
    """Calculate the proportion of verified answer sentences."""

    if not report or "kept" not in report:
        return None

    total = report["kept"] + len(report.get("dropped", []))

    return round(report["kept"] / total, 4) if total else None


# ============================================================
# ASYNCHRONOUS LLM JUDGE
# ============================================================

async def judge(
    llm: Any,
    answer: str,
    reference: str
) -> int | None:
    """Ask the LLM judge for a correctness grade."""

    try:
        msg = await llm.ainvoke(
            JUDGE_PROMPT.format(
                reference=reference,
                answer=answer
            )
        )

    except Exception:
        return None

    content = msg.content

    if isinstance(content, str):
        text = content
    else:
        text = "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict)
        )

    found = re.fullmatch(r"[012]", text.strip())

    return int(found.group(0)) if found else None


# ============================================================
# ASYNCHRONOUS GENERATION BENCHMARK
# ============================================================

async def _main() -> int:

    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawTextHelpFormatter
    )

    ap.add_argument(
        "--dataset",
        default=str(ROOT / "eval" / "datasets" / "zoo_hard")
    )

    ap.add_argument(
        "--llm",
        action="store_true",
        help="Use the configured LLM (default: extractive)"
    )

    ap.add_argument(
        "--judge",
        action="store_true",
        help="LLM-as-judge for fix correctness"
    )

    ap.add_argument(
        "--limit",
        type=int,
        help="Only the first N queries"
    )

    ap.add_argument(
        "--no-save",
        action="store_true"
    )

    args = ap.parse_args()

    settings = get_settings()

    # Validate benchmark configuration

    if args.limit is not None and args.limit <= 0:
        ap.error("--limit must be positive")

    if not (Path(args.dataset) / "corpus.jsonl").is_file():
        ap.error(
            f"Missing corpus.jsonl in {args.dataset}. "
            "Select an available dataset with --dataset."
        )

    dataset = load_dataset(args.dataset)

    queries = (
        dataset.queries[:args.limit]
        if args.limit
        else dataset.queries
    )

    if not queries:
        ap.error("Dataset contains no evaluation queries")

    # Build the existing benchmark store

    store, mapping = build_store(dataset)

    try:

        doc_of = {
            rid: sorted(docs)[0]
            for rid, docs in mapping.items()
        }

        memory_docs = {
            d["doc_id"]
            for d in dataset.corpus
            if d.get("source", "captured") == "captured"
        }

        tools = StebTools(store, settings=settings)

        tools.retriever.sync()

        # Initialize the existing LangGraph agent

        agent = StebAgent(
            InProcessBackend(tools),
            settings=settings,
            use_llm=args.llm
        )

        judge_llm = (
            get_chat_model(settings)
            if args.judge
            else None
        )

        runs: list[dict[str, Any]] = []

        print("\n" + "=" * 60)
        print("STEB GENERATION BENCHMARK")
        print("=" * 60)
        print(f"Dataset: {dataset.name}")
        print(f"Corpus documents: {len(dataset.corpus)}")
        print(f"Evaluation queries: {len(queries)}")
        print(f"LLM: {agent.llm_label}")
        print("=" * 60 + "\n")

        # ====================================================
        # PROCESS ALL QUERIES IN ONE EVENT LOOP
        # ====================================================

        for i, q in enumerate(queries, start=1):

            if agent.llm is not None:
                agent.llm_error = None

            start = time.perf_counter()

            # Important fix:
            # Reuse the same asynchronous event loop.

            result = await agent.arun(q["query"])

            seconds = time.perf_counter() - start

            cited = [
                doc_of.get(int(c["record_id"]), "?")
                for c in result.citations
            ]

            cited_memory = [
                d for d in cited
                if d in memory_docs
            ]

            relevant = list(q.get("relevant", []))

            reference = q.get("answer") or ""

            f1 = (
                fix_f1(result.answer, reference)
                if relevant and not result.abstained
                else 0.0
            )

            # Detect actual LLM generation

            llm_used = (
                result.llm != "extractive"
                and bool(result.llm)
            )

            # Detect extractive fallback

            fallback = args.llm and any(
                step.startswith(
                    "generate_with_citations: extractive answer"
                )
                for step in result.trace
            )

            # Prepare retrieved contexts for RAGAS

            generation_attempted = any(
                step.startswith("generate_with_citations:")
                for step in result.trace
            )

            retrieved_contexts = (
                [
                    format_sources([hit])
                    for hit in result.hits
                ]
                if not result.abstained or generation_attempted
                else []
            )

            run = {

                # Existing benchmark information

                "qid": q["qid"],
                "category": q.get("category"),
                "variant": q.get("variant"),
                "relevant": relevant,
                "abstained": result.abstained,

                # Existing citation metrics

                "cited": cited,
                "cited_memory": cited_memory,
                "cited_kb": len(cited) - len(cited_memory),

                # Existing generation metrics

                "fix_f1": round(f1, 4),
                "groundedness": groundedness(
                    result.verification
                ),
                "latency_s": round(seconds, 3),
                "iterations": result.iterations,

                # Full answer and RAGAS preparation

                "answer": result.answer,
                "query": q["query"],
                "reference": reference,
                "retrieved_contexts": retrieved_contexts,

                # New LLM monitoring metrics

                "llm_used": llm_used,
                "llm": result.llm,
                "fallback": fallback,
                "llm_error": agent.llm_error,

                # Agent execution trace

                "trace": result.trace,
            }

            # Optional LLM-as-judge

            if (
                judge_llm is not None
                and relevant
                and not result.abstained
            ):
                run["judge"] = await judge(
                    judge_llm,
                    result.answer,
                    reference
                )

            runs.append(run)

            # Display execution progress

            if args.llm:

                print(
                    f"[{i}/{len(queries)}] "
                    f"{q['qid']} | "
                    f"LLM used: {llm_used} | "
                    f"Fallback: {fallback} | "
                    f"Abstained: {result.abstained} | "
                    f"Latency: {seconds:.2f}s"
                )

                if agent.llm_error:
                    print(f"LLM error: {agent.llm_error}")

            elif i % 25 == 0:
                print(f"{i}/{len(queries)} answered")

        # ====================================================
        # GROUP BENCHMARK RESULTS
        # ====================================================

        answerable = [
            r for r in runs
            if r["relevant"]
        ]

        unanswerable = [
            r for r in runs
            if not r["relevant"]
        ]

        answered = [
            r for r in answerable
            if not r["abstained"]
        ]

        with_mem_cites = [
            r for r in answered
            if r["cited_memory"]
        ]

        def rate(xs: list[Any]) -> float | None:
            return round(fmean(xs), 4) if xs else None

        # ====================================================
        # COMPUTE EVALUATION METRICS
        # ====================================================

        summary = {

            "n": len(runs),

            # New LLM metrics

            "n_llm_used": sum(
                r["llm_used"] for r in runs
            ),

            "llm_usage_rate": rate([
                r["llm_used"] for r in runs
            ]),

            "n_fallback": sum(
                r["fallback"] for r in runs
            ),

            "fallback_rate": rate([
                r["fallback"] for r in runs
            ]) if args.llm else None,

            "n_llm_errors": sum(
                bool(r["llm_error"]) for r in runs
            ),

            # Existing metrics

            "n_answerable": len(answerable),

            "n_unanswerable": len(unanswerable),

            "answer_rate_answerable": rate([
                not r["abstained"]
                for r in answerable
            ]),

            "abstention_rate_unanswerable": rate([
                r["abstained"]
                for r in unanswerable
            ]),

            "abstention_accuracy": rate(
                [
                    not r["abstained"]
                    for r in answerable
                ]
                +
                [
                    r["abstained"]
                    for r in unanswerable
                ]
            ),

            "memory_abstention_accuracy": rate(
                [
                    not r["abstained"]
                    for r in answerable
                ]
                +
                [
                    r["abstained"]
                    or not r["cited_memory"]
                    for r in unanswerable
                ]
            ),

            "unanswerable_answered_from_kb": rate([
                not r["abstained"]
                and not r["cited_memory"]
                for r in unanswerable
            ]),

            "citation_precision_memory": rate([
                sum(
                    d in r["relevant"]
                    for d in r["cited_memory"]
                ) / len(r["cited_memory"])
                for r in with_mem_cites
            ]),

            "citation_recall": rate([
                any(
                    d in r["relevant"]
                    for d in r["cited"]
                )
                for r in answerable
            ]),

            "fix_f1_mean": rate([
                r["fix_f1"]
                for r in answerable
            ]),

            "fix_correct_rate": rate([
                r["fix_f1"] >= 0.6
                for r in answerable
            ]),

            "groundedness_mean": rate([
                r["groundedness"]
                for r in answered
                if r["groundedness"] is not None
            ]),

            "unanswerable_citing_memory": rate([
                bool(r["cited_memory"])
                for r in unanswerable
                if not r["abstained"]
            ]),

            "latency_s_median": round(
                median(
                    r["latency_s"]
                    for r in runs
                ),
                3
            ),

            "latency_s_mean": round(
                fmean(
                    r["latency_s"]
                    for r in runs
                ),
                3
            ),
        }

        # Optional judge metrics

        graded = [
            r["judge"]
            for r in runs
            if r.get("judge") is not None
        ]

        if graded:

            summary["judge_mean_0_2"] = round(
                fmean(graded),
                4
            )

            summary["judge_correct_rate"] = round(
                fmean(g == 2 for g in graded),
                4
            )

        # ====================================================
        # RESULTS BY QUERY VARIANT
        # ====================================================

        by_variant: dict[str, list[dict[str, Any]]] = (
            defaultdict(list)
        )

        for r in runs:
            by_variant[str(r["variant"])].append(r)

        per_variant = {

            v: {

                "n": len(rs),

                "abstention_accuracy": rate([
                    not r["abstained"]
                    if r["relevant"]
                    else r["abstained"]
                    for r in rs
                ]),

                "citation_recall": rate([
                    any(
                        d in r["relevant"]
                        for d in r["cited"]
                    )
                    for r in rs
                    if r["relevant"]
                ]),
            }

            for v, rs in sorted(by_variant.items())
        }

        # ====================================================
        # BUILD FINAL RESULTS
        # ====================================================

        payload = {

            "benchmark": "generation",

            "dataset": dataset.name,

            "created_at": datetime.now(UTC).isoformat(
                timespec="seconds"
            ),

            "git": git_state(ROOT),

            "config": {

                "llm": agent.llm_label,

                "judge": (
                    settings.llm_provider
                    if judge_llm is not None
                    else None
                ),

                "agent_retrieval_mode": (
                    settings.agent_retrieval_mode
                ),

                "relevance_threshold": (
                    settings.relevance_threshold
                ),

                "max_loops": (
                    settings.agent_max_corrective_loops
                ),

                "embedding_model": (
                    settings.embedding_model
                ),

                "reranker_model": (
                    settings.reranker_model
                ),

                "n_corpus_docs": len(dataset.corpus),
            },

            "summary": summary,

            "per_variant": per_variant,

            "hand_check_sample": [
                r for r in runs
                if r["relevant"]
            ][::15][:8],

            "runs": runs,
        }

        # ====================================================
        # DISPLAY RESULTS
        # ====================================================

        print("\n" + "=" * 60)
        print("BENCHMARK RESULTS")
        print("=" * 60)

        print(
            json.dumps(
                {
                    "config": payload["config"],
                    "summary": summary
                },
                indent=2
            )
        )

        # ====================================================
        # SAVE RESULTS
        # ====================================================

        if not args.no_save:

            stamp = datetime.now(UTC).strftime(
                "%Y%m%dT%H%M%SZ"
            )

            path = (
                ROOT
                / "eval"
                / "results"
                / f"generation_{dataset.name}_{stamp}.json"
            )

            path.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            path.write_text(
                json.dumps(
                    payload,
                    indent=2,
                    ensure_ascii=False
                ),
                encoding="utf-8"
            )

            print(f"\nResults written to {path}")

        return 0

    finally:

        store.close()


# ============================================================
# SINGLE EVENT LOOP ENTRY POINT
# ============================================================

def main() -> int:
    """Run all benchmark queries in one asynchronous event loop."""

    return asyncio.run(_main())


if __name__ == "__main__":
    raise SystemExit(main())