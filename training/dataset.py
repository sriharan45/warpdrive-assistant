"""Memory-efficient, story-boundary-safe next-token dataset for TinyLM."""

from __future__ import annotations

from array import array
import bisect
import json
from pathlib import Path
from typing import Iterator

import torch

from tokenizer.char_tokenizer import CharacterTokenizer


class NextTokenDataset:
    """Streams a JSONL split into a compact int16 token buffer with strict story boundaries.

    Data strategy:
    - Reads the JSONL file sequentially line by line without duplicating story strings in RAM.
    - Encodes each story with `tokenizer.encode(text, add_eos=True)` so no story is silently
      truncated and `<EOS>` explicitly marks story termination.
    - Stores token IDs in a compact 2-byte `array('h')` buffer and slices CPU `torch.long`
      tensors `[B, T]` only per mini-batch.
    - Samples sliding windows strictly within individual stories using cumulative per-story
      window offsets: a window never crosses `<EOS>` into the next story, and `<EOS>` is only
      ever predicted as a final target token at the end of its own story.
    """

    def __init__(
        self,
        jsonl_path: str | Path,
        tokenizer: CharacterTokenizer,
        context_length: int,
    ) -> None:
        if context_length <= 0:
            raise ValueError(f"context_length must be positive, got {context_length}.")

        self.source_path = Path(jsonl_path)
        if not self.source_path.is_file():
            raise FileNotFoundError(f"Dataset file not found: {self.source_path}")

        self.context_length = context_length
        self.vocab_size = tokenizer.get_vocab_size()
        self.eos_id = tokenizer.eos_id
        if self.vocab_size > 32767:
            raise ValueError(f"vocab_size {self.vocab_size} exceeds signed int16 storage limit.")

        token_buffer = array("h")
        story_starts = array("I")
        story_lengths = array("I")
        cum_windows = array("Q")

        story_count = 0
        short_stories_skipped = 0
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
                story_count += 1
                if story_len < context_length + 1:
                    short_stories_skipped += 1
                    continue

                story_start = len(token_buffer)
                token_buffer.extend(encoded)
                windows_in_story = story_len - context_length
                running_windows += windows_in_story

                story_starts.append(story_start)
                story_lengths.append(story_len)
                cum_windows.append(running_windows)

        if running_windows == 0:
            raise ValueError(
                f"Dataset {self.source_path} produced 0 valid within-story windows for "
                f"context_length={context_length} (stories={story_count}, "
                f"short_stories_skipped={short_stories_skipped})."
            )

        self._tokens = token_buffer
        self._story_starts = story_starts
        self._story_lengths = story_lengths
        self._cum_windows = cum_windows

        self.story_count = story_count
        self.indexed_story_count = len(story_starts)
        self.short_stories_skipped = short_stories_skipped
        self.total_tokens = len(token_buffer)
        self.num_windows = running_windows

    def __len__(self) -> int:
        return self.num_windows

    def get_window(self, window_idx: int) -> tuple[array[int], array[int]]:
        """Return raw (x_slice, y_slice) strictly inside one story for `window_idx`."""
        if window_idx < 0 or window_idx >= self.num_windows:
            raise IndexError(f"window_idx {window_idx} out of range [0, {self.num_windows - 1}].")

        story_idx = bisect.bisect_right(self._cum_windows, window_idx)
        prev_cum = self._cum_windows[story_idx - 1] if story_idx > 0 else 0
        local_offset = window_idx - prev_cum

        token_start = self._story_starts[story_idx] + local_offset
        t = self.context_length
        return (
            self._tokens[token_start : token_start + t],
            self._tokens[token_start + 1 : token_start + t + 1],
        )

    def _build_batch_from_windows(self, window_indices: list[int]) -> tuple[torch.Tensor, torch.Tensor]:
        x_rows: list[array[int]] = []
        y_rows: list[array[int]] = []
        for win_idx in window_indices:
            x_row, y_row = self.get_window(win_idx)
            x_rows.append(x_row)
            y_rows.append(y_row)

        x = torch.tensor(x_rows, dtype=torch.long, device="cpu")
        y = torch.tensor(y_rows, dtype=torch.long, device="cpu")
        return x, y

    def sample_batch(self, batch_size: int, generator: torch.Generator) -> tuple[torch.Tensor, torch.Tensor]:
        """Sample a random CPU batch (x, y) of shape [batch_size, context_length]."""
        if batch_size <= 0:
            raise ValueError(f"batch_size must be positive, got {batch_size}.")
        window_indices = torch.randint(0, self.num_windows, (batch_size,), generator=generator).tolist()
        return self._build_batch_from_windows(window_indices)

    def iter_eval_batches(
        self,
        batch_size: int,
        num_batches: int,
        seed: int = 42,
    ) -> Iterator[tuple[torch.Tensor, torch.Tensor]]:
        """Yield reproducible validation batches without mutating training RNG state."""
        if batch_size <= 0 or num_batches <= 0:
            raise ValueError("batch_size and num_batches must be positive integers.")
        eval_gen = torch.Generator(device="cpu")
        eval_gen.manual_seed(seed)
        for _ in range(num_batches):
            yield self.sample_batch(batch_size, eval_gen)
