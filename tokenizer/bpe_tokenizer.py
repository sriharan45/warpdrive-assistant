"""Experimental Byte Pair Encoding (BPE) tokenizer for TinyLM (Phase 11).

Isolated research implementation trained exclusively on training stories to
benchmark subword tokenization against the production CharacterTokenizer.
Does not replace `tokenizer/char_tokenizer.py` or `tokenizer/char_vocab.json`.
"""

from __future__ import annotations

import argparse
import collections
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Iterable, Sequence


PAD_TOKEN = "<PAD>"
UNK_TOKEN = "<UNK>"
BOS_TOKEN = "<BOS>"
EOS_TOKEN = "<EOS>"

SPECIAL_TOKENS: tuple[str, ...] = (PAD_TOKEN, UNK_TOKEN, BOS_TOKEN, EOS_TOKEN)

# Attaches optional leading space to words/numbers/symbols while covering 100% of characters.
PRETOKEN_RE = re.compile(r" ?[^\W\d_]+| ?\d+| ?[^\s\w]+| ?_+|\s+")


def pretokenize(text: str) -> list[str]:
    """Split text losslessly into word/punctuation/whitespace pre-tokens."""
    if not text:
        return []
    return PRETOKEN_RE.findall(text)


def _merge_pair_in_word(word: tuple[str, ...], pair: tuple[str, str], merged: str) -> tuple[str, ...]:
    """Merge all non-overlapping occurrences of `pair` inside `word`."""
    if len(word) < 2:
        return word
    first, second = pair
    out: list[str] = []
    i = 0
    n = len(word)
    while i < n:
        if i + 1 < n and word[i] == first and word[i + 1] == second:
            out.append(merged)
            i += 2
        else:
            out.append(word[i])
            i += 1
    return tuple(out)


class BPETokenizer:
    """Deterministic character-base BPE subword tokenizer with special tokens."""

    tokenizer_type: str = "bpe"

    def __init__(self) -> None:
        self.token_to_id: dict[str, int] = {}
        self.id_to_token: dict[int, str] = {}
        self.merges: list[tuple[str, str]] = []
        self.merge_ranks: dict[tuple[str, str], int] = {}
        self.base_char_count: int = 0
        self.metadata: dict[str, Any] = {}
        self._encode_cache: dict[str, tuple[int, ...]] = {}

    @property
    def pad_id(self) -> int:
        self._require_initialized()
        return self.token_to_id[PAD_TOKEN]

    @property
    def unk_id(self) -> int:
        self._require_initialized()
        return self.token_to_id[UNK_TOKEN]

    @property
    def bos_id(self) -> int:
        self._require_initialized()
        return self.token_to_id[BOS_TOKEN]

    @property
    def eos_id(self) -> int:
        self._require_initialized()
        return self.token_to_id[EOS_TOKEN]

    def _require_initialized(self) -> None:
        if not self.token_to_id or not self.id_to_token:
            raise RuntimeError("BPETokenizer is not initialized. Call train() or load() first.")

    def get_vocab_size(self) -> int:
        self._require_initialized()
        return len(self.token_to_id)

    def train(
        self,
        texts: Iterable[str],
        vocab_size: int,
        seed: int = 42,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Train deterministic BPE merges from training texts up to `vocab_size`."""
        if not isinstance(vocab_size, int) or isinstance(vocab_size, bool) or vocab_size <= len(SPECIAL_TOKENS):
            raise ValueError(
                f"vocab_size must be an integer > {len(SPECIAL_TOKENS)}, got {vocab_size!r}."
            )

        piece_counts: collections.Counter[tuple[str, ...]] = collections.Counter()
        unique_chars: set[str] = set()
        num_texts = 0

        for idx, text in enumerate(texts):
            if not isinstance(text, str):
                raise TypeError(f"Expected str at index {idx}, got {type(text).__name__}.")
            num_texts += 1
            unique_chars.update(text)
            for piece in pretokenize(text):
                piece_counts[tuple(piece)] += 1

        if num_texts == 0:
            raise ValueError("Cannot train BPETokenizer on empty text collection.")

        sorted_chars = sorted(unique_chars)
        base_vocab = list(SPECIAL_TOKENS) + sorted_chars
        if vocab_size < len(base_vocab):
            raise ValueError(
                f"Target vocab_size ({vocab_size}) is smaller than minimum base vocabulary "
                f"({len(base_vocab)} = {len(SPECIAL_TOKENS)} special + {len(sorted_chars)} chars)."
            )

        vocab_tokens = list(base_vocab)
        merges: list[tuple[str, str]] = []
        num_merges_target = vocab_size - len(base_vocab)

        # Build initial pair counts and inverted index from pair -> set of piece tuples.
        pair_counts: collections.Counter[tuple[str, str]] = collections.Counter()
        pair_to_pieces: dict[tuple[str, str], set[tuple[str, ...]]] = collections.defaultdict(set)

        for word, freq in piece_counts.items():
            if len(word) < 2:
                continue
            for i in range(len(word) - 1):
                pair = (word[i], word[i + 1])
                pair_counts[pair] += freq
                pair_to_pieces[pair].add(word)

        for _ in range(num_merges_target):
            # Pick highest frequency pair with deterministic lexicographic tie-breaking.
            best_pair: tuple[str, str] | None = None
            best_freq = 0
            for pair, freq in pair_counts.items():
                if freq <= 0:
                    continue
                if freq > best_freq or (freq == best_freq and (best_pair is None or pair < best_pair)):
                    best_freq = freq
                    best_pair = pair

            if best_pair is None or best_freq < 2:
                break

            merged_tok = best_pair[0] + best_pair[1]
            merges.append(best_pair)
            vocab_tokens.append(merged_tok)

            affected_words = list(pair_to_pieces.get(best_pair, ()))
            for old_word in affected_words:
                freq = piece_counts.pop(old_word, 0)
                if freq <= 0:
                    continue

                # Subtract old pair contributions
                for i in range(len(old_word) - 1):
                    p = (old_word[i], old_word[i + 1])
                    pair_counts[p] -= freq
                    if pair_counts[p] <= 0:
                        pair_counts.pop(p, None)
                    pair_to_pieces[p].discard(old_word)

                new_word = _merge_pair_in_word(old_word, best_pair, merged_tok)
                piece_counts[new_word] += freq

                # Add updated pair contributions
                if len(new_word) >= 2:
                    for i in range(len(new_word) - 1):
                        p = (new_word[i], new_word[i + 1])
                        pair_counts[p] += freq
                        pair_to_pieces[p].add(new_word)

            pair_to_pieces.pop(best_pair, None)

        self.token_to_id = {tok: idx for idx, tok in enumerate(vocab_tokens)}
        self.id_to_token = {idx: tok for idx, tok in enumerate(vocab_tokens)}
        self.merges = merges
        self.merge_ranks = {pair: rank for rank, pair in enumerate(merges)}
        self.base_char_count = len(sorted_chars)
        self._encode_cache.clear()
        self.metadata = {
            "seed": seed,
            "requested_vocab_size": vocab_size,
            "actual_vocab_size": len(vocab_tokens),
            "num_merges": len(merges),
            "num_training_texts": num_texts,
            "base_char_count": len(sorted_chars),
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **(metadata or {}),
        }

    def _encode_piece(self, piece: str) -> tuple[int, ...]:
        cached = self._encode_cache.get(piece)
        if cached is not None:
            return cached

        symbols = [ch if ch in self.token_to_id else UNK_TOKEN for ch in piece]
        while len(symbols) >= 2:
            best_rank: int | None = None
            best_pair: tuple[str, str] | None = None
            for i in range(len(symbols) - 1):
                pair = (symbols[i], symbols[i + 1])
                rank = self.merge_ranks.get(pair)
                if rank is not None and (best_rank is None or rank < best_rank):
                    best_rank = rank
                    best_pair = pair
            if best_pair is None:
                break
            symbols = list(_merge_pair_in_word(tuple(symbols), best_pair, best_pair[0] + best_pair[1]))

        ids = tuple(self.token_to_id[sym] for sym in symbols)
        if len(self._encode_cache) < 50000:
            self._encode_cache[piece] = ids
        return ids

    def encode(
        self,
        text: str,
        add_bos: bool = False,
        add_eos: bool = False,
    ) -> list[int]:
        """Encode string into BPE subword token IDs, mapping unseen chars to <UNK>."""
        self._require_initialized()
        if not isinstance(text, str):
            raise TypeError(f"Expected str for encode(), got {type(text).__name__}.")

        ids: list[int] = []
        if add_bos:
            ids.append(self.bos_id)

        for piece in pretokenize(text):
            ids.extend(self._encode_piece(piece))

        if add_eos:
            ids.append(self.eos_id)
        return ids

    def decode(
        self,
        token_ids: Sequence[int],
        skip_special_tokens: bool = False,
    ) -> str:
        """Decode BPE token IDs back into a string."""
        self._require_initialized()
        skip_ids = {self.pad_id, self.bos_id, self.eos_id} if skip_special_tokens else set()

        pieces: list[str] = []
        for token_id in token_ids:
            if not isinstance(token_id, int) or isinstance(token_id, bool):
                raise TypeError(f"Expected int token ID, got {type(token_id).__name__}.")
            if token_id not in self.id_to_token:
                raise ValueError(f"Token ID {token_id} out of range [0, {self.get_vocab_size() - 1}].")
            if token_id in skip_ids:
                continue
            pieces.append(self.id_to_token[token_id])
        return "".join(pieces)

    def save(
        self,
        vocab_path: str | Path,
        merges_path: str | Path | None = None,
    ) -> tuple[Path, Path]:
        """Save BPE vocabulary JSON and unambiguous merges file."""
        self._require_initialized()
        v_path = Path(vocab_path)
        m_path = Path(merges_path) if merges_path is not None else v_path.with_name("bpe_merges.txt")
        v_path.parent.mkdir(parents=True, exist_ok=True)
        m_path.parent.mkdir(parents=True, exist_ok=True)

        vocab_payload = {
            "tokenizer_type": self.tokenizer_type,
            "vocab_size": self.get_vocab_size(),
            "base_char_count": self.base_char_count,
            "num_merges": len(self.merges),
            "special_tokens": {
                "pad_token": PAD_TOKEN,
                "unk_token": UNK_TOKEN,
                "bos_token": BOS_TOKEN,
                "eos_token": EOS_TOKEN,
                "ids": {tok: self.token_to_id[tok] for tok in SPECIAL_TOKENS},
            },
            "token_to_id": self.token_to_id,
            "id_to_token": {str(idx): tok for idx, tok in self.id_to_token.items()},
            "merges_file": m_path.name,
            "metadata": self.metadata,
        }
        with v_path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(vocab_payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")

        with m_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(f"# TinyLM experimental BPE merges (vocab_size={self.get_vocab_size()}, merges={len(self.merges)})\n")
            for a, b in self.merges:
                handle.write(f"{json.dumps(a, ensure_ascii=False)}\t{json.dumps(b, ensure_ascii=False)}\n")

        return v_path, m_path

    @classmethod
    def load(
        cls,
        vocab_path: str | Path,
        merges_path: str | Path | None = None,
    ) -> BPETokenizer:
        """Load BPETokenizer from saved vocabulary JSON and merges text file."""
        v_path = Path(vocab_path)
        payload = json.loads(v_path.read_text(encoding="utf-8"))
        if payload.get("tokenizer_type") != cls.tokenizer_type:
            raise ValueError(f"Expected tokenizer_type='bpe', got {payload.get('tokenizer_type')!r}.")

        m_path = (
            Path(merges_path)
            if merges_path is not None
            else v_path.with_name(payload.get("merges_file", "bpe_merges.txt"))
        )
        if not m_path.is_file():
            raise FileNotFoundError(f"BPE merges file not found: {m_path}")

        merges: list[tuple[str, str]] = []
        for line_num, line in enumerate(m_path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 2:
                raise ValueError(f"Malformed merge line {line_num} in {m_path}.")
            a = json.loads(parts[0])
            b = json.loads(parts[1])
            merges.append((a, b))

        token_to_id = {str(k): int(v) for k, v in payload["token_to_id"].items()}
        id_to_token = {int(v): k for k, v in token_to_id.items()}
        if len(token_to_id) != payload["vocab_size"] or len(id_to_token) != payload["vocab_size"]:
            raise ValueError("Inconsistent BPE vocabulary mapping.")

        for special in SPECIAL_TOKENS:
            if special not in token_to_id:
                raise ValueError(f"Missing special token {special!r} in {v_path}.")

        tok = cls()
        tok.token_to_id = token_to_id
        tok.id_to_token = id_to_token
        tok.merges = merges
        tok.merge_ranks = {pair: rank for rank, pair in enumerate(merges)}
        tok.base_char_count = int(payload.get("base_char_count", 0))
        tok.metadata = dict(payload.get("metadata") or {})
        return tok


def load_texts_from_jsonl(path: str | Path) -> list[str]:
    """Read story strings from a JSONL split."""
    src = Path(path)
    if not src.is_file():
        raise FileNotFoundError(f"Dataset file not found: {src}")
    texts: list[str] = []
    with src.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                texts.append(json.loads(stripped)["text"])
    return texts


def main() -> None:
    parser = argparse.ArgumentParser(description="Train experimental BPETokenizer on expanded training split.")
    parser.add_argument("--train-path", type=Path, default=Path("data/expanded/processed/train.jsonl"))
    parser.add_argument("--vocab-size", type=int, default=512)
    parser.add_argument("--vocab-out", type=Path, default=Path("tokenizer/bpe_vocab.json"))
    parser.add_argument("--merges-out", type=Path, default=Path("tokenizer/bpe_merges.txt"))
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    texts = load_texts_from_jsonl(args.train_path)
    tok = BPETokenizer()
    tok.train(
        texts,
        vocab_size=args.vocab_size,
        seed=args.seed,
        metadata={"dataset_source": args.train_path.as_posix(), "validation_used_for_vocab": False},
    )
    tok.save(args.vocab_out, args.merges_out)
    print(
        f"Saved experimental BPE tokenizer: actual_vocab_size={tok.get_vocab_size()}, "
        f"merges={len(tok.merges)}, base_chars={tok.base_char_count}"
    )


if __name__ == "__main__":
    main()
