"""Backward-compatible wrapper around TinyLM inference loader and engine (Phase 8 / Phase 15)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from generation.engine import (
    GenerationConfig,
    GenerationResult,
    run_generation_loop,
)
from generation.loader import TokenizerType, load_inference_components, validate_cpu_device
from model.tinylm import TinyLM


def load_inference_artifacts(
    checkpoint_path: str | Path = "checkpoints/best.pt",
    vocab_path: str | Path = "tokenizer/char_vocab.json",
    device: str = "cpu",
    merges_path: str | Path | None = None,
    tokenizer_type: str = "auto",
) -> tuple[TinyLM, TokenizerType, dict[str, Any]]:
    """Safely load a TinyLM checkpoint and matching tokenizer onto CPU."""
    return load_inference_components(
        checkpoint_path=checkpoint_path,
        vocab_path=vocab_path,
        merges_path=merges_path,
        tokenizer_type=tokenizer_type,
        device=device,
    )


class TinyLMGenerator:
    """Backward-compatible autoregressive generator delegating to shared inference loop."""

    def __init__(
        self,
        model: TinyLM,
        tokenizer: TokenizerType,
        checkpoint_metadata: dict[str, Any] | None = None,
        max_allowed_tokens: int | None = None,
    ) -> None:
        if tokenizer.get_vocab_size() != model.config.vocab_size:
            raise ValueError(
                f"Tokenizer vocab size ({tokenizer.get_vocab_size()}) != model vocab_size ({model.config.vocab_size})."
            )
        if tokenizer.tokenizer_type != model.config.tokenizer_type:
            raise ValueError(
                f"Tokenizer type ({tokenizer.tokenizer_type!r}) != model tokenizer_type ({model.config.tokenizer_type!r})."
            )
        self.model = model.to("cpu")
        self.model.eval()
        self.tokenizer = tokenizer
        self.checkpoint_metadata = checkpoint_metadata or {}
        self.max_allowed_tokens = max_allowed_tokens

    @classmethod
    def from_checkpoint(
        cls,
        checkpoint_path: str | Path = "checkpoints/best.pt",
        vocab_path: str | Path = "tokenizer/char_vocab.json",
        device: str = "cpu",
        merges_path: str | Path | None = None,
        tokenizer_type: str = "auto",
        max_allowed_tokens: int | None = None,
    ) -> TinyLMGenerator:
        """Construct a ready-to-use TinyLMGenerator from a saved checkpoint."""
        validate_cpu_device(device)
        model, tokenizer, payload = load_inference_artifacts(
            checkpoint_path=checkpoint_path,
            vocab_path=vocab_path,
            device=device,
            merges_path=merges_path,
            tokenizer_type=tokenizer_type,
        )
        return cls(
            model=model,
            tokenizer=tokenizer,
            checkpoint_metadata=payload,
            max_allowed_tokens=max_allowed_tokens,
        )

    def generate(
        self,
        prompt: str,
        config: GenerationConfig | None = None,
        **overrides: Any,
    ) -> GenerationResult:
        """Autoregressively generate continuation text via the shared CPU decoding loop."""
        return run_generation_loop(
            model=self.model,
            tokenizer=self.tokenizer,
            prompt=prompt,
            config=config,
            overrides=overrides,
            checkpoint_metadata=self.checkpoint_metadata,
            max_allowed_tokens=self.max_allowed_tokens,
        )
