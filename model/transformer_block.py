"""Pre-LayerNorm Transformer block and feed-forward network for TinyLM."""

from __future__ import annotations

import torch
import torch.nn as nn

from model.attention import CausalSelfAttention


class FeedForwardNetwork(nn.Module):
    """Position-wise two-layer feed-forward network with GELU activation."""

    def __init__(self, hidden_dim: int, ffn_dim: int, dropout: float) -> None:
        super().__init__()
        self.fc1 = nn.Linear(hidden_dim, ffn_dim)
        self.act = nn.GELU()
        self.fc2 = nn.Linear(ffn_dim, hidden_dim)
        self.fc2._is_residual_proj = True  # type: ignore[attr-defined]
        self.dropout = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Transform [B, T, hidden_dim] -> [B, T, ffn_dim] -> [B, T, hidden_dim]."""
        return self.dropout(self.fc2(self.act(self.fc1(x))))


class TransformerBlock(nn.Module):
    """Pre-LayerNorm decoder-only Transformer block.

    Architecture order per block:
        x = x + CausalSelfAttention(LayerNorm(x))
        x = x + FeedForwardNetwork(LayerNorm(x))
    """

    def __init__(
        self,
        hidden_dim: int,
        num_heads: int,
        head_dim: int,
        context_length: int,
        ffn_dim: int,
        dropout: float,
    ) -> None:
        super().__init__()
        self.ln1 = nn.LayerNorm(hidden_dim)
        self.attn = CausalSelfAttention(
            hidden_dim=hidden_dim,
            num_heads=num_heads,
            head_dim=head_dim,
            context_length=context_length,
            dropout=dropout,
        )
        self.ln2 = nn.LayerNorm(hidden_dim)
        self.ffn = FeedForwardNetwork(
            hidden_dim=hidden_dim,
            ffn_dim=ffn_dim,
            dropout=dropout,
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Apply pre-LayerNorm causal self-attention and FFN with residual connections."""
        x = x + self.attn(self.ln1(x))
        x = x + self.ffn(self.ln2(x))
        return x
