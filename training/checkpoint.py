"""Safe checkpoint saving and loading for TinyLM (Phase 6)."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import torch

from model.tinylm import TinyLM, TinyLMConfig
from training.config import TrainingConfig


REQUIRED_CHECKPOINT_KEYS = {
    "model_state_dict",
    "optimizer_state_dict",
    "step",
    "training_config",
    "model_config",
    "vocab_size",
    "best_val_loss",
    "seed",
}


def save_checkpoint(
    path: str | Path,
    model: TinyLM,
    optimizer: torch.optim.Optimizer,
    step: int,
    training_config: TrainingConfig,
    best_val_loss: float,
) -> Path:
    """Persist a validated TinyLM training checkpoint to disk."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "model_state_dict": model.state_dict(),
        "optimizer_state_dict": optimizer.state_dict(),
        "step": int(step),
        "training_config": training_config.to_dict(),
        "model_config": asdict(model.config),
        "vocab_size": int(model.config.vocab_size),
        "best_val_loss": float(best_val_loss),
        "seed": int(training_config.seed),
    }
    torch.save(payload, target)
    return target


def load_checkpoint(
    path: str | Path,
    model: TinyLM,
    optimizer: torch.optim.Optimizer | None = None,
) -> dict[str, Any]:
    """Safely load and validate a TinyLM checkpoint onto CPU."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Checkpoint file not found: {source}")

    payload = torch.load(source, map_location="cpu", weights_only=True)
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid checkpoint format in {source}: expected dict.")

    missing = REQUIRED_CHECKPOINT_KEYS - set(payload.keys())
    if missing:
        raise ValueError(f"Checkpoint {source} is missing required keys: {sorted(missing)}")

    ckpt_vocab_size = payload["vocab_size"]
    if ckpt_vocab_size != model.config.vocab_size:
        raise ValueError(
            f"Checkpoint vocab_size ({ckpt_vocab_size}) does not match model vocab_size ({model.config.vocab_size})."
        )

    ckpt_model_cfg = payload["model_config"]
    expected_cfg = asdict(model.config)
    structural_keys = ("num_layers", "hidden_dim", "num_heads", "head_dim", "context_length", "ffn_dim")
    for key in structural_keys:
        if ckpt_model_cfg.get(key) != expected_cfg.get(key):
            raise ValueError(
                f"Incompatible checkpoint model_config['{key}']={ckpt_model_cfg.get(key)} "
                f"(expected {expected_cfg.get(key)})."
            )

    if not isinstance(payload["step"], int) or payload["step"] < 0:
        raise ValueError(f"Invalid checkpoint step: {payload['step']!r}")

    model.load_state_dict(payload["model_state_dict"], strict=True)
    if optimizer is not None:
        optimizer.load_state_dict(payload["optimizer_state_dict"])

    return payload
