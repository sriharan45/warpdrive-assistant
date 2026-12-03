"""Padding-aware next-token dataset loader for BPE-512 TinyLM training (Phase 12).

Preserves every valid story regardless of length:
- Stories with `len(tokens) >= context_length + 1` contribute `len(tokens) - context_length`
  contiguous sliding windows strictly inside that story (zero silent truncation).
- Short stories with `2 <= len(tokens) <= context_length` are preserved in full as a single
  window `(tokens[:-1], tokens[1:])` and right-padded to the batch length (`<= context_length`)
  using `pad_id`, with `attention_mask=0` on padded positions.
- Right-padding strictly follows `<EOS>`, so `<PAD>` never predicts real tokens and
  `CrossEntropyLoss(ignore_index=pad_id)` ignores all padded targets cleanly.
"""

from __future__ import annotations

from array import array
import bisect
import json
from pathlib import Path
from typing import Iterator

import torch

from tokenizer.bpe_tokenizer import BPETokenizer


class PaddedNextTokenDataset:
    """Memory-efficient BPE next-token dataset preserving both short and long stories."""

    def __init__(
        self,
        jsonl_path: str | Path,
        tokenizer: BPETokenizer,
        context_length: int,
    ) -> None:
        if context_length <= 0:
            raise ValueError(f"context_length must be positive, got {context_length}.")

        self.source_path = Path(jsonl_path)
        if not self.source_path.is_file():
            raise FileNotFoundError(f"Dataset file not found: {self.source_path}")

        self.context_length = context_length
        self.vocab_size = tokenizer.get_vocab_size()
        self.pad_id = tokenizer.pad_id
        self.eos_id = tokenizer.eos_id
        if self.vocab_size > 32767:
            raise ValueError(f"vocab_size {self.vocab_size} exceeds signed int16 storage limit.")

        token_buffer = array("h")
        story_starts = array("I")
        story_lengths = array("I")
        cum_windows = array("Q")

        story_count = 0
        padded_short_stories = 0
        running_windows = 0

        with self.source_path.open("r", encoding="utf-8") as handle:
            for line_num, line in enumerate(handle, start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                record = json.loads(stripped)
                if not isinstance(record, dict) or not isinstance(record.get("text"), str):
                    raise ValueError(f"Invalid record in {self.source_path}:{line_num}.")

                encoded = tokenizer.encode(record["text"], add_eos=True)
                for tid in encoded:
                    if tid < 0 or tid >= self.vocab_size:
                        raise ValueError(
                            f"Out-of-range token ID {tid} (vocab_size={self.vocab_size}) "
                            f"at {self.source_path}:{line_num}."
                        )

                story_len = len(encoded)
                if story_len < 2:
                    raise ValueError(
                        f"Story at {self.source_path}:{line_num} has < 2 tokens incl. <EOS>."
                    )

                story_start = len(token_buffer)
                token_buffer.extend(encoded)
                story_count += 1

                if story_len <= context_length:
                    padded_short_stories += 1
                    windows_in_story = 1
                else:
                    windows_in_story = story_len - context_length

                running_windows += windows_in_story
                story_starts.append(story_start)
                story_lengths.append(story_len)
                cum_windows.append(running_windows)

        if running_windows == 0:
            raise ValueError(f"Dataset {self.source_path} contains 0 valid stories.")

        self._tokens = token_buffer
        self._story_starts = story_starts
        self._story_lengths = story_lengths
        self._cum_windows = cum_windows

        self.story_count = story_count
        self.padded_short_stories = padded_short_stories
        self.total_tokens = len(token_buffer)
        self.num_windows = running_windows

    def __len__(self) -> int:
        return self.num_windows

    def get_raw_window(self, window_idx: int) -> tuple[list[int], list[int]]:
        """Return unpadded (x_tokens, y_tokens) strictly within one story."""
        if window_idx < 0 or window_idx >= self.num_windows:
            raise IndexError(f"window_idx {window_idx} out of range [0, {self.num_windows - 1}].")

        story_idx = bisect.bisect_right(self._cum_windows, window_idx)
        prev_cum = self._cum_windows[story_idx - 1] if story_idx > 0 else 0
        local_offset = window_idx - prev_cum

        start = self._story_starts[story_idx]
        story_len = self._story_lengths[story_idx]

        if story_len <= self.context_length:
            # Short story preserved in full: x = tokens[:-1], y = tokens[1:] (ends at <EOS>).
            seq_len = story_len - 1
            x_slice = list(self._tokens[start : start + seq_len])
            y_slice = list(self._tokens[start + 1 : start + seq_len + 1])
            return x_slice, y_slice

        token_start = start + local_offset
        t = self.context_length
        return (
            list(self._tokens[token_start : token_start + t]),
            list(self._tokens[token_start + 1 : token_start + t + 1]),
        )

    def collate_windows(
        self,
        window_indices: list[int],
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Build padded CPU tensors `(x, y, attention_mask)` for a list of window indices."""
        raw_pairs = [self.get_raw_window(idx) for idx in window_indices]
        batch_len = max(len(x_row) for x_row, _ in raw_pairs)

        x_batch: list[list[int]] = []
        y_batch: list[list[int]] = []
        mask_batch: list[list[int]] = []

        for x_row, y_row in raw_pairs:
            valid_len = len(x_row)
            pad_len = batch_len - valid_len
            if pad_len > 0:
                x_batch.append(x_row + [self.pad_id] * pad_len)
                y_batch.append(y_row + [self.pad_id] * pad_len)
                mask_batch.append([1] * valid_len + [0] * pad_len)
            else:
                x_batch.append(x_row)
                y_batch.append(y_row)
                mask_batch.append([1] * valid_len)

        return (
            torch.tensor(x_batch, dtype=torch.long, device="cpu"),
            torch.tensor(y_batch, dtype=torch.long, device="cpu"),
            torch.tensor(mask_batch, dtype=torch.long, device="cpu"),
        )

    def sample_batch(
        self,
        batch_size: int,
        generator: torch.Generator,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Sample a random CPU batch `(x, y, attention_mask)`."""
        if batch_size <= 0:
            raise ValueError(f"batch_size must be positive, got {batch_size}.")
        indices = torch.randint(0, self.num_windows, (batch_size,), generator=generator).tolist()
        return self.collate_windows(indices)

    def iter_eval_batches(
        self,
        batch_size: int,
        num_batches: int,
        seed: int = 42,
    ) -> Iterator[tuple[torch.Tensor, torch.Tensor, torch.Tensor]]:
        """Yield deterministic validation batches without mutating training RNG state."""
        if batch_size <= 0 or num_batches <= 0:
            raise ValueError("batch_size and num_batches must be positive integers.")
        eval_gen = torch.Generator(device="cpu")
        eval_gen.manual_seed(seed)
        for _ in range(num_batches):
            yield self.sample_batch(batch_size, eval_gen)
