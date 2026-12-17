"""Evaluate STEB generation results using RAGAS."""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv
from langchain_google_genai import (
    ChatGoogleGenerativeAI,
    GoogleGenerativeAIEmbeddings,
)

from ragas import EvaluationDataset, evaluate
from ragas.llms import LangchainLLMWrapper
from ragas.embeddings import LangchainEmbeddingsWrapper
from ragas.metrics import (
    Faithfulness,
    ResponseRelevancy,
    LLMContextPrecisionWithReference,
    LLMContextRecall,
)
from ragas.run_config import RunConfig


ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = ROOT / "eval" / "results"

load_dotenv(ROOT / ".env")


# ============================================================
# LOAD GENERATION RESULTS
# ============================================================

def load_generation_results(path=None):

    if path is None:

        files = sorted(
            RESULTS_DIR.glob("generation_*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )

        if not files:
            raise FileNotFoundError(
                "No generation results found. "
                "Run run_generation.py without --no-save."
            )

        path = files[0]

    path = Path(path)

    payload = json.loads(
        path.read_text(encoding="utf-8")
    )

    return path, payload


# ============================================================
# PREPARE RAGAS DATASET
# ============================================================

def prepare_dataset(payload, limit=None):

    samples = []
    query_ids = []
    skipped = 0

    for run in payload["runs"]:

        # Abstention is evaluated separately by STEB.
        if run.get("abstained"):
            skipped += 1
            continue

        # Reference-based metrics require ground truth.
        if not run.get("relevant"):
            skipped += 1
            continue

        question = run.get("query", "")
        response = run.get("answer", "")
        reference = run.get("reference", "")
        contexts = run.get("retrieved_contexts", [])

        if not (
            question
            and response
            and reference
            and contexts
        ):
            skipped += 1
            continue

        samples.append({
            "user_input": question,
            "response": response,
            "reference": reference,
            "retrieved_contexts": contexts,
        })

        query_ids.append(run["qid"])

    if limit is not None:
        samples = samples[:limit]
        query_ids = query_ids[:limit]

    if not samples:
        raise ValueError(
            "No eligible samples found for RAGAS."
        )

    return (
        EvaluationDataset.from_list(samples),
        query_ids,
        skipped,
    )


# ============================================================
# INITIALIZE EVALUATION MODELS
# ============================================================

def initialize_models():

    api_key = os.getenv("GOOGLE_API_KEY")

    if not api_key:
        raise RuntimeError(
            "GOOGLE_API_KEY is missing from .env"
        )

    # Gemini acts as the evaluation judge.

    judge = ChatGoogleGenerativeAI(
        model="gemini-2.5-flash",
        google_api_key=api_key,
        temperature=0,
        max_retries=2,
    )

    # Embeddings used for answer relevancy.

    embeddings = GoogleGenerativeAIEmbeddings(
        model="models/gemini-embedding-001",
        google_api_key=api_key,
    )

    return (
        LangchainLLMWrapper(judge),
        LangchainEmbeddingsWrapper(embeddings),
    )


# ============================================================
# MAIN EVALUATION
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description="Evaluate STEB using RAGAS"
    )

    parser.add_argument(
        "--input",
        type=Path,
        help="Path to a generation results JSON file",
    )

    parser.add_argument(
        "--limit",
        type=int,
        help="Maximum number of eligible samples",
    )

    parser.add_argument(
        "--no-save",
        action="store_true",
    )

    args = parser.parse_args()

    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive")

    source_path, payload = load_generation_results(
        args.input
    )

    dataset, query_ids, skipped = prepare_dataset(
        payload,
        args.limit,
    )

    evaluator_llm, evaluator_embeddings = (
        initialize_models()
    )

    # ========================================================
    # RAGAS METRICS
    # ========================================================

    metrics = [

        # Is the answer supported by the retrieved documents?
        Faithfulness(),

        # Does the answer address the user's question?
        ResponseRelevancy(strictness=1),

        # Are relevant contexts ranked before irrelevant ones?
        LLMContextPrecisionWithReference(),

        # Does the context contain the reference information?
        LLMContextRecall(),
    ]

    # Sequential execution reduces concurrent API requests.

    run_config = RunConfig(
        timeout=120,
        max_retries=2,
        max_wait=30,
        max_workers=1,
    )

    print("\n" + "=" * 60)
    print("STEB RAGAS EVALUATION")
    print("=" * 60)

    print(f"Input: {source_path.name}")
    print(f"Dataset: {payload.get('dataset')}")
    print(f"Generation model: {payload['config']['llm']}")
    print("Evaluation model: Gemini 2.5 Flash")
    print("Embedding model: Gemini Embedding 001")
    print(f"Evaluation samples: {len(query_ids)}")
    print(f"Ineligible samples skipped: {skipped}")

    print("=" * 60 + "\n")

    # ========================================================
    # EXECUTE RAGAS
    # ========================================================

    result = evaluate(
        dataset=dataset,
        metrics=metrics,
        llm=evaluator_llm,
        embeddings=evaluator_embeddings,
        run_config=run_config,
        raise_exceptions=False,
        show_progress=True,
    )

    # ========================================================
    # PROCESS RESULTS
    # ========================================================

    df = result.to_pandas()

    df.insert(0, "qid", query_ids)

    summary = {}
    valid_counts = {}

    for metric in metrics:

        name = metric.name

        if name not in df.columns:
            summary[name] = None
            valid_counts[name] = 0
            continue

        valid_scores = df[name].dropna()

        valid_counts[name] = len(valid_scores)

        summary[name] = (
            round(float(valid_scores.mean()), 4)
            if len(valid_scores) > 0
            else None
        )

    print("\n" + "=" * 60)
    print("RAGAS RESULTS")
    print("=" * 60)

    for name, score in summary.items():

        if score is None:
            print(f"{name}: FAILED / NO VALID SCORE")
        else:
            print(f"{name}: {score:.4f}")

        print(
            f"  Valid scores: "
            f"{valid_counts[name]}/{len(query_ids)}"
        )

    # ========================================================
    # SAVE RESULTS
    # ========================================================

    output = {

        "benchmark": "ragas",

        "dataset": payload.get("dataset"),

        "created_at": datetime.now(UTC).isoformat(),

        "source_file": source_path.name,

        "generation_model": payload["config"]["llm"],

        "evaluation_model": "gemini-2.5-flash",

        "embedding_model": "gemini-embedding-001",

        "n_samples": len(query_ids),

        "n_ineligible": skipped,

        "summary": summary,

        "valid_score_counts": valid_counts,

        "generation_summary": payload.get("summary"),

        "runs": json.loads(
            df.to_json(
                orient="records",
                force_ascii=False,
            )
        ),
    }

    if not args.no_save:

        RESULTS_DIR.mkdir(
            parents=True,
            exist_ok=True,
        )

        stamp = datetime.now(UTC).strftime(
            "%Y%m%dT%H%M%SZ"
        )

        output_path = (
            RESULTS_DIR
            / f"ragas_{payload.get('dataset')}_{stamp}.json"
        )

        output_path.write_text(
            json.dumps(
                output,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            ),
            encoding="utf-8",
        )

        csv_path = output_path.with_suffix(".csv")

        df.to_csv(csv_path, index=False)

        print(f"\nJSON results: {output_path}")
        print(f"CSV results: {csv_path}")

    if any(
        count < len(query_ids)
        for count in valid_counts.values()
    ):
        print(
            "\nWARNING: Some metric scores are missing. "
            "Check API quota and evaluation errors."
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())