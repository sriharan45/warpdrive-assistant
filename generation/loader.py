"""Standalone checkpoint and tokenizer loading for TinyLM inference (Phase 15).

Decoupled from the `training` package so inference deployments require only
`model`, `tokenizer`, and `generation`.
"""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
from typing import Any, Union

import torch

from model.tinylm import TinyLM, TinyLMConfig
from tokenizer.bpe_tokenizer import BPETokenizer
from tokenizer.char_tokenizer import CharacterTokenizer


DEFAULT_CHECKPOINT_PATH = Path("checkpoints/bpe_512/best.pt")
DEFAULT_VOCAB_PATH = Path("tokenizer/bpe_vocab.json")

TokenizerType = Union[BPETokenizer, CharacterTokenizer]

SUPPORTED_TOKENIZER_TYPES = frozenset({"bpe", "character"})

REQUIRED_CHECKPOINT_KEYS = frozenset(
    {
        "model_state_dict",
        "optimizer_state_dict",
        "step",
        "training_config",
        "model_config",
        "vocab_size",
        "best_val_loss",
        "seed",
    }
)

EXPECTED_SPECIAL_IDS: dict[str, int] = {
    "pad_id": 0,
    "unk_id": 1,
    "bos_id": 2,
    "eos_id": 3,
}


def validate_cpu_device(device: str) -> str:
    """Validate that inference targets CPU only."""
    if not isinstance(device, str) or device.lower() != "cpu":
        raise ValueError(f"Only 'cpu' device is supported for TinyLM inference, got {device!r}.")
    return "cpu"


def _read_vocab_metadata(vocab_path: str | Path) -> dict[str, Any]:
    """Read and validate basic JSON metadata from a vocabulary file."""
    path = Path(vocab_path)
    if not path.is_file():
        raise FileNotFoundError(f"Tokenizer vocabulary file not found: {path}")

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in vocabulary file {path}: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"Vocabulary file {path} must contain a JSON object.")
    return payload


def detect_tokenizer_type(vocab_path: str | Path) -> str:
    """Detect tokenizer type ('bpe' or 'character') from vocabulary metadata."""
    payload = _read_vocab_metadata(vocab_path)
    detected = payload.get("tokenizer_type")
    if detected is None:
        detected = "bpe" if "merges_file" in payload or "num_merges" in payload else "character"

    if not isinstance(detected, str) or detected not in SUPPORTED_TOKENIZER_TYPES:
        raise ValueError(
            f"Unsupported tokenizer_type {detected!r} in {vocab_path}; "
            f"expected one of {sorted(SUPPORTED_TOKENIZER_TYPES)}."
        )
    return detected


def validate_special_token_ids(tokenizer: TokenizerType) -> None:
    """Verify required special-token IDs exist, are distinct, and match TinyLM conventions."""
    actual = {
        "pad_id": tokenizer.pad_id,
        "unk_id": tokenizer.unk_id,
        "bos_id": tokenizer.bos_id,
        "eos_id": tokenizer.eos_id,
    }
    for attr_name, expected_id in EXPECTED_SPECIAL_IDS.items():
        token_id = actual[attr_name]
        if not isinstance(token_id, int) or isinstance(token_id, bool) or token_id != expected_id:
            raise ValueError(
                f"Incompatible special token ID for {attr_name}: expected {expected_id}, got {token_id!r}."
            )


def load_tokenizer(
    vocab_path: str | Path = DEFAULT_VOCAB_PATH,
    merges_path: str | Path | None = None,
    tokenizer_type: str = "auto",
) -> TokenizerType:
    """Load a BPE or character tokenizer and verify its type and special-token IDs."""
    if not isinstance(tokenizer_type, str) or tokenizer_type not in {"auto", *SUPPORTED_TOKENIZER_TYPES}:
        raise ValueError(
            f"Unsupported tokenizer_type {tokenizer_type!r}; expected 'auto', 'bpe', or 'character'."
        )

    detected_type = detect_tokenizer_type(vocab_path)
    if tokenizer_type != "auto" and tokenizer_type != detected_type:
        raise ValueError(
            f"Requested tokenizer_type={tokenizer_type!r} does not match vocabulary file "
            f"metadata tokenizer_type={detected_type!r} in {vocab_path}."
        )

    if detected_type == "bpe":
        tokenizer: TokenizerType = BPETokenizer.load(vocab_path=vocab_path, merges_path=merges_path)
    else:
        if merges_path is not None:
            raise ValueError(
                f"'merges_path' ({merges_path}) cannot be used with character tokenizer {vocab_path}."
            )
        tokenizer = CharacterTokenizer.load(vocab_path)

    validate_special_token_ids(tokenizer)
    return tokenizer


def load_checkpoint_payload(checkpoint_path: str | Path = DEFAULT_CHECKPOINT_PATH) -> dict[str, Any]:
    """Safely deserialize and validate a TinyLM checkpoint on CPU."""
    ckpt_path = Path(checkpoint_path)
    if not ckpt_path.is_file():
        raise FileNotFoundError(f"Checkpoint file not found: {ckpt_path}")

    payload = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid checkpoint format in {ckpt_path}: expected dict.")

    missing = REQUIRED_CHECKPOINT_KEYS - set(payload.keys())
    if missing:
        raise ValueError(f"Checkpoint {ckpt_path} is missing required keys: {sorted(missing)}")

    step = payload["step"]
    if not isinstance(step, int) or isinstance(step, bool) or step < 0:
        raise ValueError(f"Invalid checkpoint step in {ckpt_path}: {step!r}")

    ckpt_vocab_size = payload["vocab_size"]
    if not isinstance(ckpt_vocab_size, int) or isinstance(ckpt_vocab_size, bool) or ckpt_vocab_size <= 0:
        raise ValueError(f"Invalid checkpoint vocab_size in {ckpt_path}: {ckpt_vocab_size!r}")

    raw_model_cfg = payload["model_config"]
    if not isinstance(raw_model_cfg, dict):
        raise ValueError(f"Invalid checkpoint model_config in {ckpt_path}: expected dict.")

    model_config = TinyLMConfig(**raw_model_cfg)
    model_config.validate()

    if model_config.vocab_size != ckpt_vocab_size:
        raise ValueError(
            f"Checkpoint internal mismatch in {ckpt_path}: model_config.vocab_size "
            f"({model_config.vocab_size}) != payload['vocab_size'] ({ckpt_vocab_size})."
        )

    model_state = payload["model_state_dict"]
    if not isinstance(model_state, dict) or not model_state:
        raise ValueError(f"Invalid or empty model_state_dict in {ckpt_path}.")

    return payload


def extract_checkpoint_metadata(payload: dict[str, Any], model: TinyLM, tokenizer: TokenizerType) -> dict[str, Any]:
    """Build lightweight scalar metadata without retaining heavy optimizer/checkpoint state dicts."""
    return {
        "step": int(payload["step"]),
        "vocab_size": int(payload["vocab_size"]),
        "best_val_loss": float(payload["best_val_loss"]),
        "seed": int(payload["seed"]),
        "model_config": asdict(model.config),
        "training_config": dict(payload["training_config"]) if isinstance(payload["training_config"], dict) else {},
        "tokenizer_type": tokenizer.tokenizer_type,
        "parameter_count": model.count_parameters(),
    }


def load_inference_components(
    checkpoint_path: str | Path = DEFAULT_CHECKPOINT_PATH,
    vocab_path: str | Path = DEFAULT_VOCAB_PATH,
    merges_path: str | Path | None = None,
    tokenizer_type: str = "auto",
    device: str = "cpu",
) -> tuple[TinyLM, TokenizerType, dict[str, Any]]:
    """Load, cross-validate, and return CPU TinyLM model, matching tokenizer, and metadata."""
    validate_cpu_device(device)

    payload = load_checkpoint_payload(checkpoint_path)
    model_config = TinyLMConfig(**payload["model_config"])
    model_config.validate()

    tokenizer = load_tokenizer(
        vocab_path=vocab_path,
        merges_path=merges_path,
        tokenizer_type=tokenizer_type,
    )

    tok_vocab_size = tokenizer.get_vocab_size()
    if tok_vocab_size != model_config.vocab_size:
        raise ValueError(
            f"Tokenizer vocab size ({tok_vocab_size}) does not match "
            f"checkpoint model vocab size ({model_config.vocab_size})."
        )

    if tokenizer.tokenizer_type != model_config.tokenizer_type:
        raise ValueError(
            f"Tokenizer type ({tokenizer.tokenizer_type!r}) does not match "
            f"checkpoint model_config.tokenizer_type ({model_config.tokenizer_type!r})."
        )

    model = TinyLM(model_config).to("cpu")
    model.load_state_dict(payload["model_state_dict"], strict=True)
    model.eval()

    metadata = extract_checkpoint_metadata(payload, model=model, tokenizer=tokenizer)
    return model, tokenizer, metadata
