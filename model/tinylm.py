"""TinyLM GPT-style decoder-only Transformer language model (Phase 5)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn

from model.embeddings import TokenAndPositionalEmbeddings
from model.transformer_block import TransformerBlock


INTEGER_DTYPES = (torch.int8, torch.int16, torch.int32, torch.int64, torch.uint8)


def load_vocab_size(vocab_path: str | Path) -> int:
    """Read vocabulary size dynamically from the saved tokenizer artifact."""
    path = Path(vocab_path)
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    vocab_size = payload.get("vocab_size")
    token_to_id = payload.get("token_to_id")
    if not isinstance(vocab_size, int) or vocab_size <= 0:
        raise ValueError(f"Invalid vocab_size in {path}: {vocab_size!r}")
    if isinstance(token_to_id, dict) and len(token_to_id) != vocab_size:
        raise ValueError(
            f"Tokenizer artifact mismatch in {path}: vocab_size={vocab_size} != len(token_to_id)={len(token_to_id)}."
        )
    return vocab_size


@dataclass(frozen=True)
class TinyLMConfig:
    """Validated configuration for the TinyLM decoder-only Transformer."""

    vocab_size: int
    num_layers: int
    hidden_dim: int
    num_heads: int
    head_dim: int
    context_length: int
    ffn_dim: int
    dropout: float
    precision: str = "FP32"
    device: str = "CPU"
    tokenizer_type: str = "character"

    def validate(self) -> None:
        """Strictly validate all model hyperparameters without altering values."""
        int_fields = {
            "vocab_size": self.vocab_size,
            "num_layers": self.num_layers,
            "hidden_dim": self.hidden_dim,
            "num_heads": self.num_heads,
            "head_dim": self.head_dim,
            "context_length": self.context_length,
            "ffn_dim": self.ffn_dim,
        }
        for name, value in int_fields.items():
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"Configuration '{name}' must be a positive integer, got {value!r}.")

        if self.hidden_dim % self.num_heads != 0:
            raise ValueError(
                f"Incompatible configuration: hidden_dim ({self.hidden_dim}) is not divisible "
                f"by num_heads ({self.num_heads})."
            )
        if self.hidden_dim // self.num_heads != self.head_dim:
            raise ValueError(
                f"Incompatible configuration: head_dim ({self.head_dim}) does not equal "
                f"hidden_dim // num_heads ({self.hidden_dim // self.num_heads})."
            )

        if not isinstance(self.dropout, (int, float)) or isinstance(self.dropout, bool):
            raise ValueError(f"Configuration 'dropout' must be numeric, got {self.dropout!r}.")
        if not (0.0 <= float(self.dropout) < 1.0):
            raise ValueError(f"Configuration 'dropout' must be in [0.0, 1.0), got {self.dropout!r}.")

        if not isinstance(self.precision, str) or self.precision.upper() != "FP32":
            raise ValueError(f"Unsupported precision {self.precision!r}; Phase 5 baseline requires 'FP32'.")

        if not isinstance(self.device, str) or self.device.upper() != "CPU":
            raise ValueError(f"Unsupported device {self.device!r}; Phase 5 baseline requires 'CPU'.")

        if self.tokenizer_type not in {"character", "bpe"}:
            raise ValueError(
                f"Unsupported tokenizer_type {self.tokenizer_type!r}; expected 'character' or 'bpe'."
            )

    @classmethod
    def from_json(cls, config_path: str | Path, vocab_size: int) -> TinyLMConfig:
        """Load and validate TinyLMConfig from a JSON configuration file."""
        path = Path(config_path)
        with path.open("r", encoding="utf-8") as handle:
            raw: dict[str, Any] = json.load(handle)

        if "vocab_size" in raw and raw["vocab_size"] != vocab_size:
            raise ValueError(
                f"Config vocab_size ({raw['vocab_size']}) does not match tokenizer vocab_size ({vocab_size})."
            )

        config = cls(
            vocab_size=vocab_size,
            num_layers=raw["num_layers"],
            hidden_dim=raw["hidden_dim"],
            num_heads=raw["num_heads"],
            head_dim=raw["head_dim"],
            context_length=raw["context_length"],
            ffn_dim=raw["ffn_dim"],
            dropout=raw["dropout"],
            precision=raw.get("precision", "FP32"),
            device=raw.get("device", "CPU"),
            tokenizer_type=raw.get("tokenizer_type", "character"),
        )
        config.validate()
        return config

    @classmethod
    def from_project_files(
        cls,
        config_path: str | Path = "configs/baseline.json",
        vocab_path: str | Path = "tokenizer/char_vocab.json",
    ) -> TinyLMConfig:
        """Construct validated TinyLMConfig using baseline JSON and tokenizer vocab."""
        vocab_size = load_vocab_size(vocab_path)
        return cls.from_json(config_path=config_path, vocab_size=vocab_size)


class TinyLM(nn.Module):
    """GPT-style decoder-only Transformer language model initialized from scratch."""

    def __init__(self, config: TinyLMConfig) -> None:
        super().__init__()
        config.validate()
        self.config = config

        self.embeddings = TokenAndPositionalEmbeddings(
            vocab_size=config.vocab_size,
            hidden_dim=config.hidden_dim,
            context_length=config.context_length,
            dropout=float(config.dropout),
        )
        self.blocks = nn.ModuleList(
            [
                TransformerBlock(
                    hidden_dim=config.hidden_dim,
                    num_heads=config.num_heads,
                    head_dim=config.head_dim,
                    context_length=config.context_length,
                    ffn_dim=config.ffn_dim,
                    dropout=float(config.dropout),
                )
                for _ in range(config.num_layers)
            ]
        )
        self.final_norm = nn.LayerNorm(config.hidden_dim)
        # Untied output projection returning raw unnormalized vocabulary logits.
        self.lm_head = nn.Linear(config.hidden_dim, config.vocab_size, bias=False)

        self.apply(self._init_weights)

    def _init_weights(self, module: nn.Module) -> None:
        """Randomly initialize weights from scratch without pretrained parameters."""
        if isinstance(module, nn.Linear):
            std = 0.02
            if getattr(module, "_is_residual_proj", False):
                std = 0.02 / math.sqrt(2 * self.config.num_layers)
            nn.init.normal_(module.weight, mean=0.0, std=std)
            if module.bias is not None:
                nn.init.zeros_(module.bias)
        elif isinstance(module, nn.Embedding):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)
        elif isinstance(module, nn.LayerNorm):
            nn.init.ones_(module.weight)
            nn.init.zeros_(module.bias)

    def _validate_inputs(self, input_ids: torch.Tensor) -> None:
        if not isinstance(input_ids, torch.Tensor):
            raise TypeError(f"Expected input_ids to be a torch.Tensor, got {type(input_ids).__name__}.")
        if input_ids.dtype not in INTEGER_DTYPES:
            raise TypeError(
                f"Expected integer token IDs for input_ids, got dtype {input_ids.dtype}."
            )
        if input_ids.ndim != 2:
            raise ValueError(
                f"Expected input_ids with 2 dimensions [B, T], got shape {tuple(input_ids.shape)}."
            )

        batch_size, seq_len = input_ids.shape
        if batch_size < 1:
            raise ValueError(f"Batch size must be >= 1, got {batch_size}.")
        if seq_len < 1:
            raise ValueError(f"Sequence length T must be >= 1, got {seq_len}.")
        if seq_len > self.config.context_length:
            raise ValueError(
                f"Sequence length T ({seq_len}) exceeds maximum context_length ({self.config.context_length})."
            )

        min_id = int(input_ids.min().item())
        max_id = int(input_ids.max().item())
        if min_id < 0 or max_id >= self.config.vocab_size:
            raise ValueError(
                f"Token IDs out of range [0, {self.config.vocab_size - 1}]: "
                f"observed min={min_id}, max={max_id}."
            )

    def forward(self, input_ids: torch.Tensor) -> torch.Tensor:
        """Compute raw next-token logits [B, T, vocab_size] from token IDs [B, T]."""
        self._validate_inputs(input_ids)

        x = self.embeddings(input_ids)
        for block in self.blocks:
            x = block(x)
        x = self.final_norm(x)
        logits = self.lm_head(x)
        return logits

    def count_parameters(self) -> int:
        """Return total number of trainable parameters."""
        return sum(p.numel() for p in self.parameters() if p.requires_grad)

    def parameter_breakdown(self) -> dict[str, int]:
        """Return exact trainable parameter counts grouped by architectural component."""
        token_emb = sum(p.numel() for p in self.embeddings.token_embedding.parameters() if p.requires_grad)
        pos_emb = sum(p.numel() for p in self.embeddings.position_embedding.parameters() if p.requires_grad)
        attention = sum(
            p.numel() for block in self.blocks for p in block.attn.parameters() if p.requires_grad
        )
        ffn = sum(
            p.numel() for block in self.blocks for p in block.ffn.parameters() if p.requires_grad
        )
        layer_norm = sum(
            p.numel()
            for block in self.blocks
            for p in (*block.ln1.parameters(), *block.ln2.parameters())
            if p.requires_grad
        ) + sum(p.numel() for p in self.final_norm.parameters() if p.requires_grad)
        output_proj = sum(p.numel() for p in self.lm_head.parameters() if p.requires_grad)

        total = token_emb + pos_emb + attention + ffn + layer_norm + output_proj
        return {
            "token_embeddings": token_emb,
            "positional_embeddings": pos_emb,
            "attention": attention,
            "feed_forward": ffn,
            "layer_norm": layer_norm,
            "output_projection": output_proj,
            "total": total,
        }
