"""Isolated padding-aware causal attention forward path for TinyLM (Phase 12).

Leaves `model/attention.py`, `model/transformer_block.py`, and `model/tinylm.py`
character-level behavior untouched while supporting variable-length padded
batches `[B, T]` with an explicit `attention_mask` (`1` = valid, `0` = `<PAD>`).
"""

from __future__ import annotations

import math
import torch

from model.attention import CausalSelfAttention
from model.tinylm import TinyLM
from model.transformer_block import TransformerBlock


def padded_causal_self_attention(
    attn: CausalSelfAttention,
    x: torch.Tensor,
    attention_mask: torch.Tensor,
) -> torch.Tensor:
    """Compute causal multi-head self-attention blocking both future and `<PAD>` keys.

    Prevents NaN values if any query row has zero valid keys by filling all-masked
    rows safely before softmax and zeroing their attention weights afterward.
    """
    batch_size, seq_len, embed_dim = x.shape
    if seq_len > attn.context_length:
        raise ValueError(
            f"Sequence length {seq_len} exceeds configured context_length {attn.context_length}."
        )
    if attention_mask.shape != (batch_size, seq_len):
        raise ValueError(
            f"attention_mask shape {tuple(attention_mask.shape)} must match {(batch_size, seq_len)}."
        )

    q = attn.q_proj(x).view(batch_size, seq_len, attn.num_heads, attn.head_dim).transpose(1, 2)
    k = attn.k_proj(x).view(batch_size, seq_len, attn.num_heads, attn.head_dim).transpose(1, 2)
    v = attn.v_proj(x).view(batch_size, seq_len, attn.num_heads, attn.head_dim).transpose(1, 2)

    scale = 1.0 / math.sqrt(attn.head_dim)
    scores = torch.matmul(q, k.transpose(-2, -1)) * scale

    causal = attn.causal_mask[:, :, :seq_len, :seq_len]  # [1, 1, T, T]
    key_valid = attention_mask[:, None, None, :].to(dtype=torch.bool)  # [B, 1, 1, T]
    allowed = causal & key_valid  # [B, 1, T, T]

    has_valid_key = allowed.any(dim=-1, keepdim=True)  # [B, 1, T, 1]
    masked_scores = scores.masked_fill(~allowed, float("-inf"))
    # Avoid softmax(-inf) -> NaN on rows where no key is valid.
    safe_scores = masked_scores.masked_fill(~has_valid_key, 0.0)

    attn_weights = torch.softmax(safe_scores, dim=-1)
    attn_weights = attn_weights * has_valid_key.to(dtype=attn_weights.dtype)
    attn_weights = attn.attn_dropout(attn_weights)

    context = torch.matmul(attn_weights, v)
    context = context.transpose(1, 2).contiguous().view(batch_size, seq_len, embed_dim)

    query_valid = attention_mask[:, :, None].to(dtype=context.dtype)
    return attn.resid_dropout(attn.out_proj(context)) * query_valid


def padded_transformer_block(
    block: TransformerBlock,
    x: torch.Tensor,
    attention_mask: torch.Tensor,
) -> torch.Tensor:
    """Apply pre-LayerNorm block using padding-aware causal attention."""
    x = x + padded_causal_self_attention(block.attn, block.ln1(x), attention_mask)
    x = x + block.ffn(block.ln2(x))
    return x


def forward_with_padding_mask(
    model: TinyLM,
    input_ids: torch.Tensor,
    attention_mask: torch.Tensor | None = None,
) -> torch.Tensor:
    """Run TinyLM forward pass with optional `[B, T]` padding mask (`1`=valid, `0`=PAD)."""
    if attention_mask is None:
        return model(input_ids)

    model._validate_inputs(input_ids)
    if attention_mask.shape != input_ids.shape:
        raise ValueError(
            f"attention_mask shape {tuple(attention_mask.shape)} must match input_ids {tuple(input_ids.shape)}."
        )
    if attention_mask.device != input_ids.device:
        raise ValueError("attention_mask and input_ids must reside on the same device.")

    x = model.embeddings(input_ids)
    for block in model.blocks:
        x = padded_transformer_block(block, x, attention_mask)
    x = model.final_norm(x)
    return model.lm_head(x)
