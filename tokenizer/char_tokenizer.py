"""Character-level tokenizer built from scratch for TinyLM (Phase 4).

Provides the reusable `CharacterTokenizer` class with deterministic vocabulary
construction, encode/decode operations, special token management, and JSON
serialization/deserialization. Independent of model and training code.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Iterable, Sequence


PAD_TOKEN = "<PAD>"
UNK_TOKEN = "<UNK>"
BOS_TOKEN = "<BOS>"
EOS_TOKEN = "<EOS>"

SPECIAL_TOKENS: tuple[str, ...] = (PAD_TOKEN, UNK_TOKEN, BOS_TOKEN, EOS_TOKEN)
SPECIAL_TOKEN_DESCRIPTIONS: dict[str, str] = {
    PAD_TOKEN: "Padding token used to pad sequences to uniform length in batches.",
    UNK_TOKEN: "Unknown character fallback token for characters absent from training vocabulary.",
    BOS_TOKEN: "Optional beginning-of-sequence token for marking sequence start.",
    EOS_TOKEN: "Optional end-of-sequence token for marking sequence end.",
}


class CharacterTokenizer:
    """Deterministic character-level tokenizer with explicit special tokens."""

    tokenizer_type: str = "character"

    def __init__(self) -> None:
        self.token_to_id: dict[str, int] = {}
        self.id_to_token: dict[int, str] = {}
        self.observed_char_count: int = 0
        self.metadata: dict[str, Any] = {}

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
            raise RuntimeError("Tokenizer vocabulary is not initialized. Call build_vocab() or load() first.")

    def build_vocab(
        self,
        texts: Iterable[str],
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Build a deterministic character vocabulary from training texts.

        Special tokens occupy IDs 0..3 in fixed order (<PAD>, <UNK>, <BOS>, <EOS>),
        followed by unique observed characters sorted by Unicode code point.
        """
        unique_chars: set[str] = set()
        text_count = 0

        for idx, text in enumerate(texts):
            if not isinstance(text, str):
                raise TypeError(f"Expected string at index {idx}, got {type(text).__name__}.")
            text_count += 1
            unique_chars.update(text)

        if text_count == 0:
            raise ValueError("Cannot build vocabulary from an empty collection of texts.")

        sorted_chars = sorted(unique_chars)
        vocab_tokens = list(SPECIAL_TOKENS) + sorted_chars

        self.token_to_id = {token: idx for idx, token in enumerate(vocab_tokens)}
        self.id_to_token = {idx: token for idx, token in enumerate(vocab_tokens)}
        self.observed_char_count = len(sorted_chars)
        self.metadata = {
            "num_training_texts": text_count,
            "ordering": "special_tokens_first_then_sorted_unicode_codepoint",
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **(metadata or {}),
        }

    def get_vocab_size(self) -> int:
        """Return total vocabulary size including special tokens."""
        self._require_initialized()
        return len(self.token_to_id)

    def encode(
        self,
        text: str,
        add_bos: bool = False,
        add_eos: bool = False,
    ) -> list[int]:
        """Encode a string into character token IDs, mapping unseen chars to <UNK>."""
        self._require_initialized()
        if not isinstance(text, str):
            raise TypeError(f"Expected str for encode(), got {type(text).__name__}.")

        unk = self.token_to_id[UNK_TOKEN]
        ids: list[int] = []
        if add_bos:
            ids.append(self.token_to_id[BOS_TOKEN])

        ids.extend(self.token_to_id.get(ch, unk) for ch in text)

        if add_eos:
            ids.append(self.token_to_id[EOS_TOKEN])
        return ids

    def decode(
        self,
        token_ids: Sequence[int],
        skip_special_tokens: bool = False,
    ) -> str:
        """Decode a sequence of token IDs back into a string."""
        self._require_initialized()
        special_skip_ids = {self.pad_id, self.bos_id, self.eos_id} if skip_special_tokens else set()

        pieces: list[str] = []
        for token_id in token_ids:
            if not isinstance(token_id, int) or isinstance(token_id, bool):
                raise TypeError(f"Expected integer token ID, got {type(token_id).__name__}.")
            if token_id not in self.id_to_token:
                raise ValueError(f"Token ID {token_id} is out of vocabulary range [0, {self.get_vocab_size() - 1}].")
            if token_id in special_skip_ids:
                continue
            pieces.append(self.id_to_token[token_id])
        return "".join(pieces)

    def save(self, path: str | Path) -> Path:
        """Persist tokenizer configuration, vocabulary, and metadata to JSON."""
        self._require_initialized()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)

        payload = {
            "tokenizer_type": self.tokenizer_type,
            "vocab_size": self.get_vocab_size(),
            "observed_char_count": self.observed_char_count,
            "special_tokens": {
                "pad_token": PAD_TOKEN,
                "unk_token": UNK_TOKEN,
                "bos_token": BOS_TOKEN,
                "eos_token": EOS_TOKEN,
                "ids": {tok: self.token_to_id[tok] for tok in SPECIAL_TOKENS},
                "descriptions": SPECIAL_TOKEN_DESCRIPTIONS,
            },
            "token_to_id": self.token_to_id,
            "id_to_token": {str(idx): tok for idx, tok in self.id_to_token.items()},
            "metadata": self.metadata,
        }

        with target.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        return target

    @classmethod
    def load(cls, path: str | Path) -> CharacterTokenizer:
        """Load a saved CharacterTokenizer from JSON."""
        source = Path(path)
        with source.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)

        if payload.get("tokenizer_type") != cls.tokenizer_type:
            raise ValueError(
                f"Incompatible tokenizer_type '{payload.get('tokenizer_type')}', expected '{cls.tokenizer_type}'."
            )

        token_to_id = payload.get("token_to_id")
        if not isinstance(token_to_id, dict) or not token_to_id:
            raise ValueError("Invalid vocabulary file: missing or empty 'token_to_id'.")

        for special in SPECIAL_TOKENS:
            if special not in token_to_id:
                raise ValueError(f"Invalid vocabulary file: missing special token '{special}'.")

        id_to_token = {int(idx): tok for tok, idx in token_to_id.items()}
        expected_size = payload.get("vocab_size")
        if expected_size is not None and len(token_to_id) != expected_size:
            raise ValueError(
                f"Vocabulary size mismatch: header says {expected_size}, mapping has {len(token_to_id)} entries."
            )
        if len(id_to_token) != len(token_to_id):
            raise ValueError("Invalid vocabulary file: duplicate token IDs detected.")

        raw_id_to_token = payload.get("id_to_token")
        if isinstance(raw_id_to_token, dict):
            parsed_reverse = {int(k): v for k, v in raw_id_to_token.items()}
            if parsed_reverse != id_to_token:
                raise ValueError("Invalid vocabulary file: 'id_to_token' does not match 'token_to_id'.")

        tokenizer = cls()
        tokenizer.token_to_id = {str(k): int(v) for k, v in token_to_id.items()}
        tokenizer.id_to_token = id_to_token
        tokenizer.observed_char_count = int(
            payload.get("observed_char_count", len(tokenizer.token_to_id) - len(SPECIAL_TOKENS))
        )
        tokenizer.metadata = dict(payload.get("metadata") or {})
        return tokenizer


def load_training_texts(train_jsonl_path: str | Path) -> list[str]:
    """Read and validate training story texts from a JSONL file."""
    path = Path(train_jsonl_path)
    if not path.is_file():
        raise FileNotFoundError(f"Training dataset file not found: {path}")

    texts: list[str] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_num, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                raise ValueError(f"Empty JSONL line at {path}:{line_num}.")
            record = json.loads(stripped)
            if not isinstance(record, dict) or "text" not in record:
                raise ValueError(f"Missing 'text' field at {path}:{line_num}.")
            text = record["text"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Invalid or empty 'text' value at {path}:{line_num}.")
            texts.append(text)

    if not texts:
        raise ValueError(f"No training records found in {path}.")
    return texts


def build_and_save_tokenizer(
    train_jsonl_path: str | Path,
    vocab_output_path: str | Path,
    dataset_source: str = "data/processed/train.jsonl",
    random_seed: int = 42,
) -> CharacterTokenizer:
    """Build a CharacterTokenizer from training JSONL only and save artifacts."""
    texts = load_training_texts(train_jsonl_path)
    tokenizer = CharacterTokenizer()
    tokenizer.build_vocab(
        texts,
        metadata={
            "dataset_source": dataset_source,
            "random_seed": random_seed,
            "validation_used_for_vocab": False,
        },
    )
    tokenizer.save(vocab_output_path)
    return tokenizer


def main() -> None:
    parser = argparse.ArgumentParser(description="Build and save TinyLM character tokenizer from training data.")
    parser.add_argument(
        "--train-path",
        type=Path,
        default=Path("data/processed/train.jsonl"),
        help="Path to training JSONL file (default: data/processed/train.jsonl).",
    )
    parser.add_argument(
        "--output-path",
        type=Path,
        default=Path("tokenizer/char_vocab.json"),
        help="Output path for saved vocabulary JSON (default: tokenizer/char_vocab.json).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Dataset split random seed recorded in metadata (default: 42).",
    )
    args = parser.parse_args()

    tokenizer = build_and_save_tokenizer(
        train_jsonl_path=args.train_path,
        vocab_output_path=args.output_path,
        dataset_source=args.train_path.as_posix(),
        random_seed=args.seed,
    )
    print(f"Saved character tokenizer to {args.output_path}")
    print(f"Observed unique training characters: {tokenizer.observed_char_count}")
    print(f"Total vocabulary size (incl. special tokens): {tokenizer.get_vocab_size()}")


if __name__ == "__main__":
    main()
