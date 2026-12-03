"""Prepare a clean, reproducible TinyStories subset for TinyLM (Phase 3).

Streams records from the Hugging Face `roneneldan/TinyStories` training split
without downloading the full dataset, cleans and deduplicates story texts,
splits reproducibly into training and validation JSONL files, and writes
manifest and statistics artifacts.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import time
from typing import Any

from datasets import load_dataset, load_dataset_builder


DATASET_ID = "roneneldan/TinyStories"
DATASET_URL = "https://huggingface.co/datasets/roneneldan/TinyStories"
DATASET_LICENSE = "cdla-sharing-1.0"
DATASET_ATTRIBUTION = (
    "Ronen Eldan & Yuanzhi Li (2023), 'TinyStories: How Small Can Language Models "
    "Be and Still Speak Coherent English?' (https://arxiv.org/abs/2305.07759)"
)
SOURCE_SPLIT = "train"
TEXT_FIELD = "text"

TARGET_TOTAL_STORIES = 5000
TARGET_TRAIN_STORIES = 4500
TARGET_VALIDATION_STORIES = 500
DEFAULT_SEED = 42


def clean_story_text(text: str) -> str:
    """Normalize line endings and trim outer whitespace while preserving story content."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.strip()


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file using fixed-size chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_split_statistics(records: list[dict[str, str]]) -> dict[str, Any]:
    """Compute character-length and count statistics for a list of story records."""
    if not records:
        return {
            "story_count": 0,
            "total_characters": 0,
            "average_characters_per_story": 0.0,
            "min_story_length_chars": 0,
            "max_story_length_chars": 0,
        }

    lengths = [len(record["text"]) for record in records]
    total_chars = sum(lengths)
    return {
        "story_count": len(records),
        "total_characters": total_chars,
        "average_characters_per_story": round(total_chars / len(records), 2),
        "min_story_length_chars": min(lengths),
        "max_story_length_chars": max(lengths),
    }


def write_jsonl(path: Path, records: list[dict[str, str]]) -> None:
    """Write records to a UTF-8 JSONL file with LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def verify_dataset_source() -> dict[str, Any]:
    """Inspect dataset builder metadata to confirm split, license, and text schema."""
    builder = load_dataset_builder(DATASET_ID)
    info = builder.info

    if SOURCE_SPLIT not in info.splits:
        raise RuntimeError(
            f"Expected split '{SOURCE_SPLIT}' not found in '{DATASET_ID}'. "
            f"Available splits: {list(info.splits.keys())}"
        )

    if TEXT_FIELD not in info.features:
        raise RuntimeError(
            f"Expected text field '{TEXT_FIELD}' not found in '{DATASET_ID}' schema. "
            f"Available features: {list(info.features.keys())}"
        )

    feature = info.features[TEXT_FIELD]
    if getattr(feature, "dtype", None) != "string":
        raise RuntimeError(
            f"Expected '{TEXT_FIELD}' to have dtype 'string', got '{getattr(feature, 'dtype', feature)}'."
        )

    split_info = info.splits[SOURCE_SPLIT]
    return {
        "builder_name": info.builder_name,
        "config_name": info.config_name,
        "available_splits": list(info.splits.keys()),
        "source_split_num_examples": split_info.num_examples,
        "source_split_num_bytes": split_info.num_bytes,
        "full_dataset_download_size_bytes": info.download_size,
        "features": {name: str(feat) for name, feat in info.features.items()},
    }


def prepare_dataset(data_dir: Path, seed: int = DEFAULT_SEED) -> tuple[dict[str, Any], dict[str, Any]]:
    """Stream, clean, deduplicate, split, and persist the TinyStories subset."""
    start_time = time.perf_counter()
    access_timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

    source_meta = verify_dataset_source()

    raw_path = data_dir / "raw" / "tinystories_subset.jsonl"
    processed_dir = data_dir / "processed"
    train_path = processed_dir / "train.jsonl"
    val_path = processed_dir / "validation.jsonl"
    manifest_path = processed_dir / "dataset_manifest.json"
    stats_path = processed_dir / "dataset_statistics.json"

    raw_path.parent.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)

    stream = load_dataset(DATASET_ID, split=SOURCE_SPLIT, streaming=True)

    total_inspected = 0
    empty_or_invalid_removed = 0
    duplicate_stories_removed = 0
    streamed_text_bytes = 0

    seen_cleaned: set[str] = set()
    cleaned_records: list[dict[str, str]] = []

    with raw_path.open("w", encoding="utf-8", newline="\n") as raw_handle:
        for stream_idx, example in enumerate(stream):
            total_inspected += 1

            raw_text = example.get(TEXT_FIELD) if isinstance(example, dict) else None
            if not isinstance(raw_text, str):
                empty_or_invalid_removed += 1
                continue

            streamed_text_bytes += len(raw_text.encode("utf-8"))
            cleaned_text = clean_story_text(raw_text)
            if not cleaned_text:
                empty_or_invalid_removed += 1
                continue

            if cleaned_text in seen_cleaned:
                duplicate_stories_removed += 1
                continue

            seen_cleaned.add(cleaned_text)
            record_id = f"tinystories_train_{stream_idx:06d}"

            raw_handle.write(json.dumps({"id": record_id, "text": raw_text}, ensure_ascii=False) + "\n")
            cleaned_records.append({"id": record_id, "text": cleaned_text})

            if len(cleaned_records) >= TARGET_TOTAL_STORIES:
                break

    if len(cleaned_records) < TARGET_TOTAL_STORIES:
        raise RuntimeError(
            f"Insufficient valid unique stories in '{DATASET_ID}' ({SOURCE_SPLIT}): "
            f"required {TARGET_TOTAL_STORIES}, found {len(cleaned_records)}."
        )

    shuffled_records = list(cleaned_records)
    rng = random.Random(seed)
    rng.shuffle(shuffled_records)

    train_records = shuffled_records[:TARGET_TRAIN_STORIES]
    val_records = shuffled_records[TARGET_TRAIN_STORIES : TARGET_TRAIN_STORIES + TARGET_VALIDATION_STORIES]

    write_jsonl(train_path, train_records)
    write_jsonl(val_path, val_records)

    processing_duration = round(time.perf_counter() - start_time, 3)

    raw_size = raw_path.stat().st_size
    train_size = train_path.stat().st_size
    val_size = val_path.stat().st_size
    total_dataset_file_size = raw_size + train_size + val_size

    source_info = {
        "dataset_id": DATASET_ID,
        "source_url": DATASET_URL,
        "access_date_utc": access_timestamp,
        "license": DATASET_LICENSE,
        "attribution": DATASET_ATTRIBUTION,
        "source_split": SOURCE_SPLIT,
        "text_field": TEXT_FIELD,
        "source_format": source_meta["builder_name"],
        "available_splits": source_meta["available_splits"],
        "full_train_examples": source_meta["source_split_num_examples"],
        "full_train_bytes": source_meta["source_split_num_bytes"],
        "full_dataset_download_size_bytes": source_meta["full_dataset_download_size_bytes"],
    }

    statistics = {
        "source": source_info,
        "preparation_config": {
            "random_seed": seed,
            "streaming": True,
            "target_valid_unique_stories": TARGET_TOTAL_STORIES,
            "target_training_stories": TARGET_TRAIN_STORIES,
            "target_validation_stories": TARGET_VALIDATION_STORIES,
        },
        "collection_and_cleaning": {
            "total_stories_inspected_from_stream": total_inspected,
            "valid_unique_stories_collected": len(cleaned_records),
            "empty_or_invalid_stories_removed": empty_or_invalid_removed,
            "duplicate_stories_removed": duplicate_stories_removed,
            "streamed_raw_text_bytes": streamed_text_bytes,
        },
        "splits": {
            "training": compute_split_statistics(train_records),
            "validation": compute_split_statistics(val_records),
            "combined_cleaned": compute_split_statistics(cleaned_records),
        },
        "file_sizes_bytes": {
            "raw_subset_jsonl": raw_size,
            "processed_train_jsonl": train_size,
            "processed_validation_jsonl": val_size,
            "total_processed_bytes": train_size + val_size,
            "total_dataset_file_size_bytes": total_dataset_file_size,
        },
        "processing_duration_seconds": processing_duration,
    }

    manifest = {
        "project": "TinyLM",
        "phase": "Phase 3 - Dataset Acquisition & Preparation",
        "source": source_info,
        "random_seed": seed,
        "streaming": True,
        "record_schema": {"id": "string", "text": "string"},
        "files": {
            "raw_subset": {
                "path": "data/raw/tinystories_subset.jsonl",
                "record_count": len(cleaned_records),
                "size_bytes": raw_size,
                "sha256": sha256_file(raw_path),
            },
            "train": {
                "path": "data/processed/train.jsonl",
                "record_count": len(train_records),
                "size_bytes": train_size,
                "sha256": sha256_file(train_path),
            },
            "validation": {
                "path": "data/processed/validation.jsonl",
                "record_count": len(val_records),
                "size_bytes": val_size,
                "sha256": sha256_file(val_path),
            },
        },
    }

    with manifest_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    with stats_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(statistics, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    return manifest, statistics


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare TinyStories subset for TinyLM.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Base data directory containing raw/ and processed/ (default: data).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Random seed for reproducible shuffling and splitting (default: {DEFAULT_SEED}).",
    )
    args = parser.parse_args()

    manifest, statistics = prepare_dataset(data_dir=args.data_dir, seed=args.seed)
    coll = statistics["collection_and_cleaning"]
    sizes = statistics["file_sizes_bytes"]
    print(f"Dataset preparation complete in {statistics['processing_duration_seconds']}s")
    print(
        f"Inspected: {coll['total_stories_inspected_from_stream']} | "
        f"Valid unique: {coll['valid_unique_stories_collected']} | "
        f"Invalid/empty removed: {coll['empty_or_invalid_stories_removed']} | "
        f"Duplicates removed: {coll['duplicate_stories_removed']}"
    )
    print(
        f"Train: {manifest['files']['train']['record_count']} stories ({sizes['processed_train_jsonl']} bytes) | "
        f"Validation: {manifest['files']['validation']['record_count']} stories ({sizes['processed_validation_jsonl']} bytes)"
    )
    print(f"Total dataset file size (raw + processed): {sizes['total_dataset_file_size_bytes']} bytes")


if __name__ == "__main__":
    main()
