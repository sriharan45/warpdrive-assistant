"""Sampling strategies for TinyLM autoregressive decoding (Phase 8)."""

from __future__ import annotations

import math
from typing import Iterable

import torch


def validate_sampling_params(
    temperature: float = 0.8,
    top_k: int | None = 40,
    top_p: float | None = 0.9,
    greedy: bool = False,
) -> None:
    """Validate sampling hyperparameters strictly without silent adjustments."""
    if not isinstance(greedy, bool):
        raise TypeError(f"'greedy' must be a bool, got {type(greedy).__name__}.")

    if (
        not isinstance(temperature, (int, float))
        or isinstance(temperature, bool)
        or not math.isfinite(float(temperature))
        or float(temperature) <= 0.0
    ):
        raise ValueError(f"'temperature' must be a finite number > 0, got {temperature!r}.")

    if top_k is not None:
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k <= 0:
            raise ValueError(f"'top_k' must be None or a positive integer, got {top_k!r}.")

    if top_p is not None:
        if (
            not isinstance(top_p, (int, float))
            or isinstance(top_p, bool)
            or not math.isfinite(float(top_p))
            or not (0.0 < float(top_p) <= 1.0)
        ):
            raise ValueError(f"'top_p' must be None or in the interval (0.0, 1.0], got {top_p!r}.")


def sample_next_token(
    logits: torch.Tensor,
    temperature: float = 0.8,
    top_k: int | None = 40,
    top_p: float | None = 0.9,
    greedy: bool = False,
    banned_token_ids: Iterable[int] = (),
    generator: torch.Generator | None = None,
) -> int:
    """Select the next token ID from 1D vocabulary logits using greedy/temp/top-k/top-p."""
    validate_sampling_params(temperature=temperature, top_k=top_k, top_p=top_p, greedy=greedy)

    if logits.ndim != 1:
        raise ValueError(f"Expected 1D logits [vocab_size], got shape {tuple(logits.shape)}.")

    filtered = logits.detach().clone().to(dtype=torch.float32, device="cpu")
    vocab_size = filtered.shape[0]
    for token_id in banned_token_ids:
        if 0 <= token_id < vocab_size:
            filtered[token_id] = float("-inf")

    if not torch.isfinite(filtered).any():
        raise ValueError("All tokens were masked out; cannot sample next token.")

    if greedy:
        return int(torch.argmax(filtered, dim=-1).item())

    scaled = filtered / float(temperature)

    if top_k is not None:
        k = min(top_k, int(torch.isfinite(scaled).sum().item()))
        top_values, _ = torch.topk(scaled, k=k)
        cutoff = top_values[-1]
        scaled = scaled.masked_fill(scaled < cutoff, float("-inf"))

    if top_p is not None and float(top_p) < 1.0:
        sorted_logits, sorted_indices = torch.sort(scaled, descending=True)
        sorted_probs = torch.softmax(sorted_logits, dim=-1)
        cumulative_probs = torch.cumsum(sorted_probs, dim=-1)

        # Remove tokens once cumulative mass exceeds top_p, always keeping the top-1 token.
        remove_mask = cumulative_probs > float(top_p)
        remove_mask[1:] = remove_mask[:-1].clone()
        remove_mask[0] = False

        sorted_logits = sorted_logits.masked_fill(remove_mask, float("-inf"))
        probs = torch.softmax(sorted_logits, dim=-1)
        sampled_pos = int(torch.multinomial(probs, num_samples=1, generator=generator).item())
        return int(sorted_indices[sampled_pos].item())

    probs = torch.softmax(scaled, dim=-1)
    return int(torch.multinomial(probs, num_samples=1, generator=generator).item())
