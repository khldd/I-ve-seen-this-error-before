"""Fine-tune the embedding model on the triplets of ``finetune/prepare.py`` (requirement R7).

Base model: ``sentence-transformers/all-MiniLM-L6-v2`` (the default ``EMBEDDING_MODEL``).
Loss: MultipleNegativesRankingLoss with one hard negative per pair (in-batch negatives plus the
mined one), no duplicate texts in a batch. The model is saved to ``finetune/outputs/model``
(gitignored) together with the training configuration.

Run from the repository root (CPU is enough, about 15 minutes):
    uv run --group finetune python finetune/train.py
"""

import argparse
import json
import time
from pathlib import Path

from datasets import Dataset
from sentence_transformers import (
    SentenceTransformer,
    SentenceTransformerTrainer,
    SentenceTransformerTrainingArguments,
)
from sentence_transformers.base.sampler import BatchSamplers
from sentence_transformers.sentence_transformer.losses import MultipleNegativesRankingLoss

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "finetune" / "data" / "train.jsonl"
OUT = ROOT / "finetune" / "outputs" / "model"
BASE = "sentence-transformers/all-MiniLM-L6-v2"


def main() -> None:
    """Train and save the fine-tuned model."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--max-seq-length", type=int, default=256)
    args = parser.parse_args()

    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line]
    dataset = Dataset.from_list(rows)
    model = SentenceTransformer(BASE)
    model.max_seq_length = args.max_seq_length
    training_args = SentenceTransformerTrainingArguments(
        output_dir=str(ROOT / "finetune" / "outputs" / "checkpoints"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        learning_rate=args.lr,
        warmup_ratio=0.1,
        batch_sampler=BatchSamplers.NO_DUPLICATES,
        save_strategy="no",
        logging_steps=10,
        seed=13,
        report_to="none",
    )
    trainer = SentenceTransformerTrainer(
        model=model,
        args=training_args,
        train_dataset=dataset,
        loss=MultipleNegativesRankingLoss(model),
    )
    start = time.perf_counter()
    trainer.train()
    seconds = time.perf_counter() - start
    model.save(str(OUT))
    config = {**vars(args), "base_model": BASE, "train_rows": len(rows), "seconds": round(seconds)}
    (OUT / "steb_training.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    print(f"saved to {OUT} after {seconds:.0f}s on {len(rows)} triplets")


if __name__ == "__main__":
    main()
