"""Token and learnable positional embedding layers for TinyLM."""

from __future__ import annotations

import torch
import torch.nn as nn


class TokenAndPositionalEmbeddings(nn.Module):
    """Combines token embeddings and learnable absolute positional embeddings."""

    def __init__(
        self,
        vocab_size: int,
        hidden_dim: int,
        context_length: int,
        dropout: float,
    ) -> None:
        super().__init__()
        self.vocab_size = vocab_size
        self.hidden_dim = hidden_dim
        self.context_length = context_length

        self.token_embedding = nn.Embedding(vocab_size, hidden_dim)
        self.position_embedding = nn.Embedding(context_length, hidden_dim)
        self.dropout = nn.Dropout(dropout)

    def forward(self, input_ids: torch.Tensor) -> torch.Tensor:
        """Embed token IDs [B, T] into contextualized representations [B, T, hidden_dim]."""
        _, seq_len = input_ids.shape
        if seq_len > self.context_length:
            raise ValueError(
                f"Sequence length {seq_len} exceeds configured context_length {self.context_length}."
            )

        positions = torch.arange(seq_len, dtype=torch.long, device=input_ids.device)
        token_embeds = self.token_embedding(input_ids)
        pos_embeds = self.position_embedding(positions)
        return self.dropout(token_embeds + pos_embeds)
