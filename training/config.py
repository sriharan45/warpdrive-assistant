"""Training configuration loading and strict validation for TinyLM (Phase 6)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TrainingConfig:
    """Validated training hyperparameters and artifact locations."""

    batch_size: int = 8
    max_steps: int = 1000
    learning_rate: float = 0.0003
    weight_decay: float = 0.01
    eval_interval: int = 100
    eval_batches: int = 10
    log_interval: int = 10
    gradient_clip: float = 1.0
    seed: int = 42
    device: str = "cpu"
    checkpoint_dir: str = "checkpoints"
    early_stopping_patience: int = 5
    train_path: str = "data/processed/train.jsonl"
    val_path: str = "data/processed/validation.jsonl"
    model_config_path: str = "configs/baseline.json"
    vocab_path: str = "tokenizer/char_vocab.json"
    log_dir: str = "experiments"

    def validate(self) -> None:
        """Validate all training hyperparameters without silently modifying values."""
        positive_ints = {
            "batch_size": self.batch_size,
            "max_steps": self.max_steps,
            "eval_interval": self.eval_interval,
            "eval_batches": self.eval_batches,
            "log_interval": self.log_interval,
        }
        for name, val in positive_ints.items():
            if not isinstance(val, int) or isinstance(val, bool) or val <= 0:
                raise ValueError(f"Training config '{name}' must be a positive integer, got {val!r}.")

        if not isinstance(self.early_stopping_patience, int) or isinstance(self.early_stopping_patience, bool):
            raise ValueError(
                f"Training config 'early_stopping_patience' must be an integer, got {self.early_stopping_patience!r}."
            )
        if self.early_stopping_patience < 0:
            raise ValueError(
                f"Training config 'early_stopping_patience' must be >= 0, got {self.early_stopping_patience!r}."
            )

        if not isinstance(self.seed, int) or isinstance(self.seed, bool) or self.seed < 0:
            raise ValueError(f"Training config 'seed' must be a non-negative integer, got {self.seed!r}.")

        if (
            not isinstance(self.learning_rate, (int, float))
            or isinstance(self.learning_rate, bool)
            or not math.isfinite(float(self.learning_rate))
            or float(self.learning_rate) <= 0.0
        ):
            raise ValueError(f"Training config 'learning_rate' must be > 0, got {self.learning_rate!r}.")

        if (
            not isinstance(self.weight_decay, (int, float))
            or isinstance(self.weight_decay, bool)
            or not math.isfinite(float(self.weight_decay))
            or float(self.weight_decay) < 0.0
        ):
            raise ValueError(f"Training config 'weight_decay' must be >= 0, got {self.weight_decay!r}.")

        if (
            not isinstance(self.gradient_clip, (int, float))
            or isinstance(self.gradient_clip, bool)
            or not math.isfinite(float(self.gradient_clip))
            or float(self.gradient_clip) <= 0.0
        ):
            raise ValueError(f"Training config 'gradient_clip' must be > 0, got {self.gradient_clip!r}.")

        if not isinstance(self.device, str) or self.device.lower() != "cpu":
            raise ValueError(
                f"Training config 'device' must be 'cpu' for CPU-only Phase 6, got {self.device!r}."
            )

        for str_field in ("checkpoint_dir", "train_path", "val_path", "model_config_path", "vocab_path", "log_dir"):
            val = getattr(self, str_field)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"Training config '{str_field}' must be a non-empty string path.")

    def to_dict(self) -> dict[str, Any]:
        """Serialize configuration to a JSON-compatible dictionary."""
        return asdict(self)

    @classmethod
    def from_json(cls, path: str | Path) -> TrainingConfig:
        """Load and validate TrainingConfig from a JSON file."""
        config_path = Path(path)
        with config_path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)

        if not isinstance(raw, dict):
            raise ValueError(f"Expected JSON object in {config_path}, got {type(raw).__name__}.")

        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        unknown = set(raw.keys()) - valid_fields
        if unknown:
            raise ValueError(f"Unknown training config keys in {config_path}: {sorted(unknown)}")

        config = cls(**raw)
        config.validate()
        return config
