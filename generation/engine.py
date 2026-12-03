"""Reusable, lifecycle-managed CPU inference engine for TinyLM (Phase 15)."""

from __future__ import annotations

from dataclasses import dataclass
import gc
from pathlib import Path
import threading
import time
from typing import Any

import torch

from generation.loader import (
    DEFAULT_CHECKPOINT_PATH,
    DEFAULT_VOCAB_PATH,
    TokenizerType,
    load_inference_components,
    validate_cpu_device,
)
from generation.sampler import sample_next_token, validate_sampling_params
from model.tinylm import TinyLM


DEFAULT_MAX_ALLOWED_TOKENS = 512

_GENERATION_CONFIG_FIELDS = frozenset(
    {"max_new_tokens", "temperature", "top_k", "top_p", "greedy", "seed", "device"}
)


def _validate_positive_int(name: str, value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"'{name}' must be a positive integer, got {value!r}.")
    return int(value)


@dataclass(frozen=True)
class GenerationConfig:
    """Validated inference and sampling hyperparameters."""

    max_new_tokens: int = 200
    temperature: float = 0.8
    top_k: int | None = 40
    top_p: float | None = 0.9
    greedy: bool = False
    seed: int | None = 42
    device: str = "cpu"

    def validate(self, max_allowed_tokens: int | None = None) -> None:
        _validate_positive_int("max_new_tokens", self.max_new_tokens)

        if max_allowed_tokens is not None:
            cap = _validate_positive_int("max_allowed_tokens", max_allowed_tokens)
            if self.max_new_tokens > cap:
                raise ValueError(
                    f"'max_new_tokens' ({self.max_new_tokens}) exceeds maximum allowed limit ({cap})."
                )

        if self.seed is not None and (
            not isinstance(self.seed, int) or isinstance(self.seed, bool) or self.seed < 0
        ):
            raise ValueError(f"'seed' must be None or a non-negative integer, got {self.seed!r}.")

        validate_cpu_device(self.device)

        validate_sampling_params(
            temperature=self.temperature,
            top_k=self.top_k,
            top_p=self.top_p,
            greedy=self.greedy,
        )


@dataclass(frozen=True)
class GenerationResult:
    """Structured output and telemetry returned from autoregressive text generation."""

    prompt: str
    generated_text: str
    full_text: str
    generated_token_ids: list[int]
    num_generated_tokens: int
    stopped_on_eos: bool
    elapsed_sec: float
    tokens_per_sec: float
    prompt_token_count: int = 0
    context_truncated: bool = False
    unk_token_count: int = 0
    tokenizer_type: str = "bpe"
    checkpoint_step: int | None = None


def resolve_generation_config(
    config: GenerationConfig | None = None,
    overrides: dict[str, Any] | None = None,
    max_allowed_tokens: int | None = None,
) -> GenerationConfig:
    """Merge config and keyword overrides, rejecting unknown keys and invalid settings."""
    extra = overrides or {}
    unknown = set(extra.keys()) - _GENERATION_CONFIG_FIELDS
    if unknown:
        raise ValueError(f"Unsupported generation parameter(s): {sorted(unknown)}.")

    base = config or GenerationConfig()
    resolved = GenerationConfig(
        max_new_tokens=extra.get("max_new_tokens", base.max_new_tokens),
        temperature=extra.get("temperature", base.temperature),
        top_k=extra.get("top_k", base.top_k),
        top_p=extra.get("top_p", base.top_p),
        greedy=extra.get("greedy", base.greedy),
        seed=extra.get("seed", base.seed),
        device=extra.get("device", base.device),
    )
    resolved.validate(max_allowed_tokens=max_allowed_tokens)
    return resolved


def run_generation_loop(
    model: TinyLM,
    tokenizer: TokenizerType,
    prompt: str,
    config: GenerationConfig | None = None,
    overrides: dict[str, Any] | None = None,
    checkpoint_metadata: dict[str, Any] | None = None,
    max_allowed_tokens: int | None = None,
    lock: threading.RLock | None = None,
) -> GenerationResult:
    """Single shared CPU autoregressive decoding implementation with telemetry."""
    if not isinstance(prompt, str):
        raise TypeError(f"Prompt must be a string, got {type(prompt).__name__}.")
    if not prompt or not prompt.strip():
        raise ValueError("Prompt must not be empty or whitespace-only.")

    cfg = resolve_generation_config(
        config=config,
        overrides=overrides,
        max_allowed_tokens=max_allowed_tokens,
    )

    if lock is not None:
        with lock:
            prompt_ids = tokenizer.encode(prompt)
    else:
        prompt_ids = tokenizer.encode(prompt)

    if not prompt_ids:
        raise ValueError("Prompt encoded to zero tokens.")

    max_ctx = model.config.context_length
    prompt_token_count = len(prompt_ids)
    context_truncated = prompt_token_count > max_ctx
    unk_token_count = sum(1 for token_id in prompt_ids if token_id == tokenizer.unk_id)
    tokenizer_type = getattr(tokenizer, "tokenizer_type", model.config.tokenizer_type)
    raw_step = (checkpoint_metadata or {}).get("step")
    checkpoint_step = int(raw_step) if isinstance(raw_step, int) and not isinstance(raw_step, bool) else None

    rng: torch.Generator | None = None
    if cfg.seed is not None:
        rng = torch.Generator(device="cpu")
        rng.manual_seed(cfg.seed)

    banned_ids = (tokenizer.pad_id, tokenizer.unk_id, tokenizer.bos_id)
    eos_id = tokenizer.eos_id

    context_ids = list(prompt_ids)
    generated_ids: list[int] = []
    stopped_on_eos = False

    model.eval()
    start_time = time.perf_counter()

    with torch.inference_mode():
        for _ in range(cfg.max_new_tokens):
            window = context_ids[-max_ctx:]
            input_tensor = torch.tensor([window], dtype=torch.long, device="cpu")
            logits = model(input_tensor)
            next_logits = logits[0, -1, :]

            next_id = sample_next_token(
                logits=next_logits,
                temperature=cfg.temperature,
                top_k=cfg.top_k,
                top_p=cfg.top_p,
                greedy=cfg.greedy,
                banned_token_ids=banned_ids,
                generator=rng,
            )
            if next_id == eos_id:
                stopped_on_eos = True
                break

            generated_ids.append(next_id)
            context_ids.append(next_id)

    elapsed = max(time.perf_counter() - start_time, 1e-9)
    generated_text = tokenizer.decode(generated_ids, skip_special_tokens=True)
    num_generated = len(generated_ids)

    return GenerationResult(
        prompt=prompt,
        generated_text=generated_text,
        full_text=prompt + generated_text,
        generated_token_ids=generated_ids,
        num_generated_tokens=num_generated,
        stopped_on_eos=stopped_on_eos,
        elapsed_sec=round(elapsed, 4),
        tokens_per_sec=round(num_generated / elapsed, 2),
        prompt_token_count=prompt_token_count,
        context_truncated=context_truncated,
        unk_token_count=unk_token_count,
        tokenizer_type=tokenizer_type,
        checkpoint_step=checkpoint_step,
    )


class TinyLMInference:
    """Lifecycle-managed CPU inference engine for TinyLM (BPE-512 default, Char-94 compatible)."""

    def __init__(
        self,
        checkpoint_path: str | Path = DEFAULT_CHECKPOINT_PATH,
        vocab_path: str | Path = DEFAULT_VOCAB_PATH,
        merges_path: str | Path | None = None,
        tokenizer_type: str = "auto",
        device: str = "cpu",
        max_allowed_tokens: int = DEFAULT_MAX_ALLOWED_TOKENS,
    ) -> None:
        validate_cpu_device(device)
        if not isinstance(tokenizer_type, str) or tokenizer_type not in {"auto", "bpe", "character"}:
            raise ValueError(
                f"Unsupported tokenizer_type {tokenizer_type!r}; expected 'auto', 'bpe', or 'character'."
            )
        self.checkpoint_path = Path(checkpoint_path)
        self.vocab_path = Path(vocab_path)
        self.merges_path = Path(merges_path) if merges_path is not None else None
        self.requested_tokenizer_type = tokenizer_type
        self.device = "cpu"
        self.max_allowed_tokens = _validate_positive_int("max_allowed_tokens", max_allowed_tokens)

        self._lock = threading.RLock()
        self._model: TinyLM | None = None
        self._tokenizer: TokenizerType | None = None
        self._metadata: dict[str, Any] = {}

    @property
    def is_loaded(self) -> bool:
        """Whether model and tokenizer are currently loaded and ready for generation."""
        with self._lock:
            return self._model is not None and self._tokenizer is not None

    def load(self, force_reload: bool = False) -> TinyLMInference:
        """Load checkpoint and tokenizer onto CPU once (idempotent unless force_reload=True)."""
        if not isinstance(force_reload, bool):
            raise TypeError(f"'force_reload' must be a bool, got {type(force_reload).__name__}.")

        with self._lock:
            if self._model is not None and self._tokenizer is not None and not force_reload:
                return self

            if force_reload and (self._model is not None or self._tokenizer is not None):
                self.unload()

            model, tokenizer, metadata = load_inference_components(
                checkpoint_path=self.checkpoint_path,
                vocab_path=self.vocab_path,
                merges_path=self.merges_path,
                tokenizer_type=self.requested_tokenizer_type,
                device=self.device,
            )
            self._model = model
            self._tokenizer = tokenizer
            self._metadata = metadata
            return self

    def unload(self) -> bool:
        """Clear tokenizer caches, release Python references, and collect garbage safely."""
        with self._lock:
            if self._model is None and self._tokenizer is None:
                return False

            if self._tokenizer is not None and hasattr(self._tokenizer, "_encode_cache"):
                cache = getattr(self._tokenizer, "_encode_cache", None)
                if isinstance(cache, dict):
                    cache.clear()

            self._model = None
            self._tokenizer = None
            self._metadata = {}

        gc.collect()
        return True

    def status(self) -> dict[str, Any]:
        """Return lightweight read-only engine lifecycle and artifact status."""
        with self._lock:
            loaded = self._model is not None and self._tokenizer is not None
            encode_cache_size: int | None = None
            if loaded and self._tokenizer is not None and hasattr(self._tokenizer, "_encode_cache"):
                cache = getattr(self._tokenizer, "_encode_cache", None)
                if isinstance(cache, dict):
                    encode_cache_size = len(cache)

            return {
                "loaded": loaded,
                "checkpoint_path": str(self.checkpoint_path),
                "vocab_path": str(self.vocab_path),
                "merges_path": str(self.merges_path) if self.merges_path is not None else None,
                "device": self.device,
                "max_allowed_tokens": self.max_allowed_tokens,
                "tokenizer_type": self._metadata.get("tokenizer_type") if loaded else None,
                "vocab_size": self._metadata.get("vocab_size") if loaded else None,
                "context_length": (
                    self._model.config.context_length if loaded and self._model is not None else None
                ),
                "parameter_count": self._metadata.get("parameter_count") if loaded else None,
                "checkpoint_step": self._metadata.get("step") if loaded else None,
                "best_val_loss": self._metadata.get("best_val_loss") if loaded else None,
                "encode_cache_size": encode_cache_size,
            }

    def generate(
        self,
        prompt: str,
        config: GenerationConfig | None = None,
        **overrides: Any,
    ) -> GenerationResult:
        """Generate text continuation from a loaded engine under serialized CPU safety."""
        with self._lock:
            if self._model is None or self._tokenizer is None:
                raise RuntimeError("Inference engine is not loaded. Call load() before generate().")

            return run_generation_loop(
                model=self._model,
                tokenizer=self._tokenizer,
                prompt=prompt,
                config=config,
                overrides=overrides,
                checkpoint_metadata=self._metadata,
                max_allowed_tokens=self.max_allowed_tokens,
                lock=self._lock,
            )

    def __enter__(self) -> TinyLMInference:
        return self.load()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.unload()
