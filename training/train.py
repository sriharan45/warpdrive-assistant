"""Command-line entry point for TinyLM training (Phase 6)."""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

import torch

from model.tinylm import TinyLM, TinyLMConfig
from tokenizer.char_tokenizer import CharacterTokenizer
from training.config import TrainingConfig
from training.dataset import NextTokenDataset
from training.trainer import Trainer


def build_trainer(
    training_config: TrainingConfig,
    checkpoint_dir: str | Path | None = None,
    log_path: str | Path | None = None,
) -> Trainer:
    """Construct seeded model, datasets, tokenizer, and Trainer on CPU."""
    torch.manual_seed(training_config.seed)

    model_config = TinyLMConfig.from_project_files(
        config_path=training_config.model_config_path,
        vocab_path=training_config.vocab_path,
    )
    tokenizer = CharacterTokenizer.load(training_config.vocab_path)

    train_dataset = NextTokenDataset(
        jsonl_path=training_config.train_path,
        tokenizer=tokenizer,
        context_length=model_config.context_length,
    )
    val_dataset = NextTokenDataset(
        jsonl_path=training_config.val_path,
        tokenizer=tokenizer,
        context_length=model_config.context_length,
    )

    model = TinyLM(model_config).to("cpu")
    return Trainer(
        model=model,
        train_dataset=train_dataset,
        val_dataset=val_dataset,
        training_config=training_config,
        checkpoint_dir=checkpoint_dir,
        log_path=log_path,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Train TinyLM decoder-only Transformer on CPU.")
    parser.add_argument(
        "--training-config",
        type=Path,
        default=Path("configs/training.json"),
        help="Path to training configuration JSON (default: configs/training.json).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="Optional override for total training steps.",
    )
    parser.add_argument(
        "--resume",
        type=Path,
        default=None,
        help="Optional checkpoint path to resume training from.",
    )
    parser.add_argument(
        "--checkpoint-dir",
        type=Path,
        default=None,
        help="Optional override directory for checkpoints.",
    )
    parser.add_argument(
        "--log-path",
        type=Path,
        default=None,
        help="Optional override path for JSONL training logs.",
    )
    parser.add_argument(
        "--train-path",
        type=str,
        default=None,
        help="Optional override path for training JSONL.",
    )
    parser.add_argument(
        "--val-path",
        type=str,
        default=None,
        help="Optional override path for validation JSONL.",
    )
    args = parser.parse_args()

    training_config = TrainingConfig.from_json(args.training_config)
    if args.train_path is not None:
        training_config = replace(training_config, train_path=args.train_path)
    if args.val_path is not None:
        training_config = replace(training_config, val_path=args.val_path)
    training_config.validate()
    trainer = build_trainer(
        training_config=training_config,
        checkpoint_dir=args.checkpoint_dir,
        log_path=args.log_path,
    )
    summary = trainer.train(max_steps=args.max_steps, resume_from=args.resume)
    print(
        f"Training finished at step {summary['final_step']} in {summary['elapsed_time_sec']}s | "
        f"last_train_loss={summary['last_train_loss']:.4f} | "
        f"best_val_loss={summary['best_val_loss']:.4f}"
    )


if __name__ == "__main__":
    main()
