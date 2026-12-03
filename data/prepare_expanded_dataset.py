"""Curated TinyStories dataset expansion and quality audit for TinyLM (Phase 9).

Streams records from `roneneldan/TinyStories` (`train` split) without downloading
the full dataset, applies strict English story curation and corruption filters,
removes exact and near-duplicate stories, audits character compatibility against the
existing 94-token vocabulary, and produces reproducible 15,000 train / 1,500
validation JSONL splits under `data/expanded/`.
"""

from __future__ import annotations

import argparse
import collections
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import re
import statistics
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

TARGET_TRAIN_STORIES = 15000
TARGET_VALIDATION_STORIES = 1500
TARGET_TOTAL_STORIES = TARGET_TRAIN_STORIES + TARGET_VALIDATION_STORIES
DEFAULT_SEED = 42

MIN_STORY_CHARS = 128
MAX_STORY_CHARS = 4000
MIN_WORDS = 20
MIN_ALPHA_RATIO = 0.60
NEAR_DUP_JACCARD_THRESHOLD = 0.80

# UTF-8 bytes decoded as Windows-1252/Latin-1 (e.g., â€™, â€œ, Ã, Â) and U+FFFD.
MOJIBAKE_CHARS = frozenset(
    {
        "\ufffd",
        "\u00a0",
        "\u00a1",
        "\u00a6",
        "\u00a9",
        "\u00ab",
        "\u00b1",
        "\u00b3",
        "\u00bb",
        "\u00c2",
        "\u00c3",
        "\u00e2",
        "\u0153",
        "\u02dc",
        "\u20ac",
        "\u2122",
    }
)
ALLOWED_TYPOGRAPHIC_NON_ASCII = frozenset(
    {
        "\u2013",  # en-dash
        "\u2014",  # em-dash
        "\u2018",  # left single quote
        "\u2019",  # right single quote
        "\u201c",  # left double quote
        "\u201d",  # right double quote
        "\u2026",  # ellipsis
    }
)
HTML_TAG_RE = re.compile(r"<[a-zA-Z/][^>]*>")
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
METADATA_PREFIXES = (
    "prompt:",
    "story:",
    "summary:",
    "features:",
    "random words:",
    "title:",
    "###",
    "{",
    "[",
)
WORD_TOKEN_RE = re.compile(r"[a-z0-9]+")


def clean_story_text(text: str) -> str:
    """Normalize line endings and trim outer whitespace while preserving content."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalized_fingerprint(text: str) -> str:
    """Create a punctuation/case/whitespace-insensitive SHA-256 digest."""
    words = WORD_TOKEN_RE.findall(text.lower())
    return hashlib.sha256(" ".join(words).encode("utf-8")).hexdigest()


def word_4gram_shingles(words: list[str]) -> set[tuple[str, ...]]:
    """Build 4-word shingle set for near-duplicate detection."""
    if len(words) < 4:
        return {tuple(words)}
    return {tuple(words[i : i + 4]) for i in range(len(words) - 3)}


def word_5gram_index_keys(words: list[str]) -> list[tuple[str, ...]]:
    """Select bounded 5-word index keys skipping generic story openings."""
    if len(words) < 5:
        return []
    keys: list[tuple[str, ...]] = []
    for i in range(0, len(words) - 4, 3):
        shingle = tuple(words[i : i + 5])
        if shingle[:4] == ("once", "upon", "a", "time"):
            continue
        keys.append(shingle)
    return keys


def evaluate_story_quality(raw_text: Any) -> tuple[str | None, str | None]:
    """Validate and classify a single story record.

    Returns (cleaned_text, None) if accepted, or (None, rejection_reason) if rejected.
    """
    if not isinstance(raw_text, str):
        return None, "invalid_schema_or_type"

    cleaned = clean_story_text(raw_text)
    if not cleaned:
        return None, "empty_or_whitespace"

    # Encoding corruption check: control chars (except \n, \t) and mojibake artifacts.
    for ch in cleaned:
        code = ord(ch)
        if code < 32 and ch not in ("\n", "\t"):
            return None, "encoding_corruption"
        if ch in MOJIBAKE_CHARS:
            return None, "encoding_corruption"

    if HTML_TAG_RE.search(cleaned) or URL_RE.search(cleaned):
        return None, "html_or_markup"

    lower_stripped = cleaned.lstrip().lower()
    if any(lower_stripped.startswith(prefix) for prefix in METADATA_PREFIXES):
        return None, "metadata_or_non_story"

    if len(cleaned) < MIN_STORY_CHARS:
        return None, "too_short_fragment"

    if len(cleaned) > MAX_STORY_CHARS:
        return None, "unusually_long_record"

    words_ws = cleaned.split()
    if len(words_ws) < MIN_WORDS:
        return None, "too_short_fragment"

    if not any(punct in cleaned for punct in (".", "!", "?")):
        return None, "metadata_or_non_story"

    # Non-English / malformed text check.
    ascii_letters = 0
    for ch in cleaned:
        code = ord(ch)
        if ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            ascii_letters += 1
        elif code > 127 and ch not in ALLOWED_TYPOGRAPHIC_NON_ASCII:
            return None, "non_english_or_malformed"

    alpha_ratio = ascii_letters / len(cleaned)
    if alpha_ratio < MIN_ALPHA_RATIO:
        return None, "non_english_or_malformed"

    mean_word_len = sum(len(w) for w in words_ws) / len(words_ws)
    if mean_word_len < 2.0 or mean_word_len > 15.0:
        return None, "non_english_or_malformed"

    return cleaned, None


def compute_detailed_statistics(records: list[dict[str, str]]) -> dict[str, Any]:
    """Compute length, distribution, and character statistics for a split."""
    if not records:
        return {
            "story_count": 0,
            "total_characters": 0,
            "average_story_length_chars": 0.0,
            "median_story_length_chars": 0.0,
            "min_story_length_chars": 0,
            "max_story_length_chars": 0,
            "length_distribution": {},
            "top_30_characters": [],
            "unique_character_count": 0,
        }

    lengths = [len(r["text"]) for r in records]
    char_counts: collections.Counter[str] = collections.Counter()
    for r in records:
        char_counts.update(r["text"])

    buckets = {
        "128_to_255": sum(1 for x in lengths if 128 <= x <= 255),
        "256_to_511": sum(1 for x in lengths if 256 <= x <= 511),
        "512_to_1023": sum(1 for x in lengths if 512 <= x <= 1023),
        "1024_to_2047": sum(1 for x in lengths if 1024 <= x <= 2047),
        "2048_to_4000": sum(1 for x in lengths if 2048 <= x <= 4000),
    }

    return {
        "story_count": len(records),
        "total_characters": sum(lengths),
        "average_story_length_chars": round(sum(lengths) / len(records), 2),
        "median_story_length_chars": float(statistics.median(lengths)),
        "min_story_length_chars": min(lengths),
        "max_story_length_chars": max(lengths),
        "length_distribution": buckets,
        "unique_character_count": len(char_counts),
        "top_30_characters": [
            {"char": ch, "count": cnt} for ch, cnt in char_counts.most_common(30)
        ],
    }


def audit_tokenizer_compatibility(
    records: list[dict[str, str]],
    vocab_path: Path,
) -> dict[str, Any]:
    """Audit curated story characters against the existing 94-token vocabulary."""
    vocab_payload = json.loads(vocab_path.read_text(encoding="utf-8"))
    token_to_id: dict[str, int] = vocab_payload["token_to_id"]
    known_chars = set(token_to_id.keys())

    char_counter: collections.Counter[str] = collections.Counter()
    unseen_examples: dict[str, list[dict[str, str]]] = collections.defaultdict(list)

    for rec in records:
        text = rec["text"]
        char_counter.update(text)
        for ch in set(text):
            if ch not in known_chars and len(unseen_examples[ch]) < 3:
                pos = text.find(ch)
                snippet = text[max(0, pos - 25) : pos + 25].replace("\n", "\\n")
                unseen_examples[ch].append({"id": rec["id"], "snippet": snippet})

    seen_char_types = [ch for ch in char_counter if ch in known_chars]
    unseen_char_counts = {ch: cnt for ch, cnt in char_counter.items() if ch not in known_chars}
    total_chars = sum(char_counter.values())
    total_unseen_occurrences = sum(unseen_char_counts.values())

    non_ascii_seen = {
        ch: {"codepoint": f"U+{ord(ch):04X}", "count": cnt}
        for ch, cnt in sorted(char_counter.items(), key=lambda x: -x[1])
        if ord(ch) > 127
    }

    return {
        "existing_vocab_size": len(token_to_id),
        "unk_token_id": token_to_id["<UNK>"],
        "total_character_occurrences": total_chars,
        "unique_characters_observed": len(char_counter),
        "represented_unique_characters": len(seen_char_types),
        "unseen_unique_characters": len(unseen_char_counts),
        "unseen_total_occurrences": total_unseen_occurrences,
        "unseen_rate_percent": round((total_unseen_occurrences / total_chars) * 100.0, 6) if total_chars else 0.0,
        "unseen_characters": [
            {
                "char": ch,
                "codepoint": f"U+{ord(ch):04X}",
                "count": cnt,
                "mapped_to_unk": True,
                "examples": unseen_examples[ch],
            }
            for ch, cnt in sorted(unseen_char_counts.items(), key=lambda x: -x[1])
        ],
        "non_ascii_characters_present": non_ascii_seen,
    }


def write_jsonl(path: Path, records: list[dict[str, str]]) -> None:
    """Write UTF-8 JSONL with LF newlines."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_baseline_texts(path: Path) -> set[str]:
    """Read cleaned story texts from a baseline JSONL file for overlap checking."""
    if not path.is_file():
        return set()
    texts: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                texts.add(json.loads(stripped)["text"])
    return texts


def verify_source_metadata() -> dict[str, Any]:
    """Verify TinyStories metadata, splits, and text schema on Hugging Face."""
    builder = load_dataset_builder(DATASET_ID)
    info = builder.info
    if SOURCE_SPLIT not in info.splits:
        raise RuntimeError(f"Split '{SOURCE_SPLIT}' missing from {DATASET_ID}.")
    if TEXT_FIELD not in info.features or getattr(info.features[TEXT_FIELD], "dtype", None) != "string":
        raise RuntimeError(f"Invalid schema in {DATASET_ID}: {info.features}")
    return {
        "builder_name": info.builder_name,
        "available_splits": list(info.splits.keys()),
        "full_train_examples": info.splits[SOURCE_SPLIT].num_examples,
        "full_dataset_download_size_bytes": info.download_size,
    }


def prepare_expanded_dataset(
    project_root: Path,
    output_dir: Path,
    seed: int = DEFAULT_SEED,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Curate, deduplicate, split, and audit the 16,500-story expanded dataset."""
    start_time = time.perf_counter()
    access_date_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")

    source_meta = verify_source_metadata()
    vocab_path = project_root / "tokenizer" / "char_vocab.json"
    baseline_train_texts = load_baseline_texts(project_root / "data" / "processed" / "train.jsonl")
    baseline_val_texts = load_baseline_texts(project_root / "data" / "processed" / "validation.jsonl")

    raw_path = output_dir / "raw" / "tinystories_expanded.jsonl"
    processed_dir = output_dir / "processed"
    train_path = processed_dir / "train.jsonl"
    val_path = processed_dir / "validation.jsonl"
    manifest_path = processed_dir / "dataset_manifest.json"
    stats_path = processed_dir / "dataset_statistics.json"

    raw_path.parent.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)

    stream_iter = enumerate(load_dataset(DATASET_ID, split=SOURCE_SPLIT, streaming=True))

    rejection_counts: collections.Counter[str] = collections.Counter()
    total_inspected = 0

    seen_exact: set[str] = set()
    seen_fingerprints: set[str] = set()
    shingle_index: dict[tuple[str, ...], list[int]] = collections.defaultdict(list)
    accepted_shingles: list[set[tuple[str, ...]]] = []

    raw_by_id: dict[str, dict[str, str]] = {}
    initial_cleaned: list[dict[str, str]] = []

    def try_accept_record(
        stream_idx: int,
        example: Any,
        excluded_exact: set[str] | None = None,
        excluded_fps: set[str] | None = None,
    ) -> dict[str, str] | None:
        nonlocal total_inspected
        total_inspected += 1
        raw_text = example.get(TEXT_FIELD) if isinstance(example, dict) else None

        cleaned, reason = evaluate_story_quality(raw_text)
        if reason is not None or cleaned is None:
            rejection_counts[reason or "unknown"] += 1
            return None

        if excluded_exact is not None and cleaned in excluded_exact:
            rejection_counts["baseline_overlap_excluded"] += 1
            return None

        if cleaned in seen_exact:
            rejection_counts["exact_duplicate"] += 1
            return None

        fp = normalized_fingerprint(cleaned)
        if excluded_fps is not None and fp in excluded_fps:
            rejection_counts["baseline_overlap_excluded"] += 1
            return None

        if fp in seen_fingerprints:
            rejection_counts["near_duplicate"] += 1
            return None

        words = WORD_TOKEN_RE.findall(cleaned.lower())
        shingles = word_4gram_shingles(words)
        index_keys = word_5gram_index_keys(words)

        candidate_counts: collections.Counter[int] = collections.Counter()
        for key in index_keys:
            bucket = shingle_index.get(key)
            if bucket and len(bucket) <= 50:
                candidate_counts.update(bucket)

        for cand_idx, shared_keys in candidate_counts.items():
            if shared_keys < 2:
                continue
            cand_shingles = accepted_shingles[cand_idx]
            union_size = len(shingles | cand_shingles)
            if union_size > 0 and (len(shingles & cand_shingles) / union_size) >= NEAR_DUP_JACCARD_THRESHOLD:
                rejection_counts["near_duplicate"] += 1
                return None

        accepted_idx = len(accepted_shingles)
        seen_exact.add(cleaned)
        seen_fingerprints.add(fp)
        accepted_shingles.append(shingles)
        for key in index_keys:
            if len(shingle_index[key]) <= 50:
                shingle_index[key].append(accepted_idx)

        record_id = f"tinystories_train_{stream_idx:06d}"
        raw_by_id[record_id] = {"id": record_id, "text": raw_text}
        return {"id": record_id, "text": cleaned}

    # Pass 1: Collect initial 16,500 qualifying records deterministically so the 15,000
    # training split remains byte-for-byte identical across Phase 9 and Phase 9.1.
    for stream_idx, example in stream_iter:
        rec = try_accept_record(stream_idx, example)
        if rec is not None:
            initial_cleaned.append(rec)
            if len(initial_cleaned) >= TARGET_TOTAL_STORIES:
                break

    if len(initial_cleaned) < TARGET_TOTAL_STORIES:
        raise RuntimeError(
            f"Only collected {len(initial_cleaned)} qualifying stories (target: {TARGET_TOTAL_STORIES})."
        )

    shuffled = list(initial_cleaned)
    rng = random.Random(seed)
    rng.shuffle(shuffled)

    train_records = shuffled[:TARGET_TRAIN_STORIES]
    initial_val_records = shuffled[TARGET_TRAIN_STORIES : TARGET_TRAIN_STORIES + TARGET_VALIDATION_STORIES]

    # Phase 9.1: Ensure expanded validation is strictly independent from baseline splits.
    baseline_all_texts = baseline_train_texts | baseline_val_texts
    baseline_all_fps = {normalized_fingerprint(t) for t in baseline_all_texts}

    kept_val_records: list[dict[str, str]] = []
    replaced_val_ids: list[str] = []
    for rec in initial_val_records:
        if rec["text"] in baseline_all_texts:
            replaced_val_ids.append(rec["id"])
            raw_by_id.pop(rec["id"], None)
        else:
            kept_val_records.append(rec)

    needed_replacements = len(replaced_val_ids)
    replacement_val_records: list[dict[str, str]] = []
    if needed_replacements > 0:
        for stream_idx, example in stream_iter:
            rec = try_accept_record(
                stream_idx,
                example,
                excluded_exact=baseline_all_texts,
                excluded_fps=baseline_all_fps,
            )
            if rec is not None:
                replacement_val_records.append(rec)
                if len(replacement_val_records) >= needed_replacements:
                    break

    if len(replacement_val_records) < needed_replacements:
        raise RuntimeError(
            f"Needed {needed_replacements} independent validation replacements, "
            f"but only found {len(replacement_val_records)}."
        )

    val_records = kept_val_records + replacement_val_records
    random.Random(seed).shuffle(val_records)

    cleaned_records = train_records + val_records
    final_raw_records = [raw_by_id[rid] for rid in sorted(raw_by_id.keys())]

    write_jsonl(raw_path, final_raw_records)
    write_jsonl(train_path, train_records)
    write_jsonl(val_path, val_records)

    duration_sec = round(time.perf_counter() - start_time, 3)

    # Baseline overlap audit
    train_text_set = {r["text"] for r in train_records}
    val_text_set = {r["text"] for r in val_records}
    baseline_overlap = {
        "expanded_train_in_baseline_train": len(train_text_set & baseline_train_texts),
        "expanded_train_in_baseline_val": len(train_text_set & baseline_val_texts),
        "expanded_val_in_baseline_train": len(val_text_set & baseline_train_texts),
        "expanded_val_in_baseline_val": len(val_text_set & baseline_val_texts),
        "expanded_train_val_overlap": len(train_text_set & val_text_set),
    }

    vocab_audit = audit_tokenizer_compatibility(cleaned_records, vocab_path)

    raw_size = raw_path.stat().st_size
    train_size = train_path.stat().st_size
    val_size = val_path.stat().st_size

    selection_criteria = {
        "preferred_source": DATASET_ID,
        "source_split": SOURCE_SPLIT,
        "min_story_chars": MIN_STORY_CHARS,
        "max_story_chars": MAX_STORY_CHARS,
        "min_words": MIN_WORDS,
        "min_ascii_alpha_ratio": MIN_ALPHA_RATIO,
        "require_sentence_punctuation": True,
        "reject_mojibake_and_control_chars": True,
        "reject_html_urls_and_metadata": True,
        "reject_exact_and_near_duplicates": f"exact + normalized_fingerprint + 4gram_jaccard>={NEAR_DUP_JACCARD_THRESHOLD}",
    }

    source_info = {
        "dataset_id": DATASET_ID,
        "source_url": DATASET_URL,
        "license": DATASET_LICENSE,
        "attribution": DATASET_ATTRIBUTION,
        "access_date_utc": access_date_utc,
        "source_split": SOURCE_SPLIT,
        "source_format": source_meta["builder_name"],
        "available_splits": source_meta["available_splits"],
        "full_train_examples": source_meta["full_train_examples"],
        "full_dataset_download_size_bytes": source_meta["full_dataset_download_size_bytes"],
    }

    statistics_payload = {
        "source": source_info,
        "random_seed": seed,
        "selection_criteria": selection_criteria,
        "collection_summary": {
            "total_records_inspected": total_inspected,
            "total_stories_accepted": len(cleaned_records),
            "total_records_rejected": sum(rejection_counts.values()),
            "rejection_counts_by_reason": dict(sorted(rejection_counts.items())),
            "processing_duration_seconds": duration_sec,
        },
        "validation_independence": {
            "kept_from_initial_split": len(kept_val_records),
            "replaced_baseline_overlaps": needed_replacements,
            "replacement_stories_added": len(replacement_val_records),
            "independent_from_baseline_train_and_val": True,
        },
        "overlap_audit": baseline_overlap,
        "splits": {
            "training": compute_detailed_statistics(train_records),
            "validation": compute_detailed_statistics(val_records),
            "combined": compute_detailed_statistics(cleaned_records),
        },
        "tokenizer_compatibility_audit": vocab_audit,
        "file_sizes_bytes": {
            "raw_expanded_jsonl": raw_size,
            "processed_train_jsonl": train_size,
            "processed_validation_jsonl": val_size,
            "total_expanded_dataset_bytes": raw_size + train_size + val_size,
        },
    }

    manifest_payload = {
        "project": "TinyLM",
        "phase": "Phase 9.1 - Curated Dataset Expansion with Independent Validation",
        "source": source_info,
        "selection_criteria": selection_criteria,
        "rejection_counts_by_reason": dict(sorted(rejection_counts.items())),
        "validation_independence": {
            "kept_from_initial_split": len(kept_val_records),
            "replaced_baseline_overlaps": needed_replacements,
            "replacement_stories_added": len(replacement_val_records),
        },
        "random_seed": seed,
        "record_schema": {"id": "string (tinystories_train_XXXXXX)", "text": "string (UTF-8)"},
        "counts": {
            "total_inspected": total_inspected,
            "total_accepted": len(cleaned_records),
            "train_count": len(train_records),
            "validation_count": len(val_records),
        },
        "files": {
            "raw_expanded": {
                "path": raw_path.relative_to(project_root).as_posix()
                if raw_path.is_relative_to(project_root)
                else str(raw_path),
                "record_count": len(cleaned_records),
                "size_bytes": raw_size,
                "sha256": sha256_file(raw_path),
            },
            "train": {
                "path": train_path.relative_to(project_root).as_posix()
                if train_path.is_relative_to(project_root)
                else str(train_path),
                "record_count": len(train_records),
                "size_bytes": train_size,
                "sha256": sha256_file(train_path),
            },
            "validation": {
                "path": val_path.relative_to(project_root).as_posix()
                if val_path.is_relative_to(project_root)
                else str(val_path),
                "record_count": len(val_records),
                "size_bytes": val_size,
                "sha256": sha256_file(val_path),
            },
        },
    }

    with manifest_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest_payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    with stats_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(statistics_payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    return manifest_payload, statistics_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare curated 16,500-story expanded TinyStories dataset.")
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path("."),
        help="Project root directory (default: current directory).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/expanded"),
        help="Output directory for expanded dataset (default: data/expanded).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Random seed for deterministic splitting (default: {DEFAULT_SEED}).",
    )
    args = parser.parse_args()

    manifest, stats = prepare_expanded_dataset(
        project_root=args.project_root.resolve(),
        output_dir=args.output_dir,
        seed=args.seed,
    )
    coll = stats["collection_summary"]
    print(f"Expanded dataset curated in {coll['processing_duration_seconds']}s")
    print(
        f"Inspected={coll['total_records_inspected']} | Accepted={coll['total_stories_accepted']} | "
        f"Rejected={coll['total_records_rejected']} {coll['rejection_counts_by_reason']}"
    )
    print(
        f"Train={manifest['counts']['train_count']} | Validation={manifest['counts']['validation_count']}"
    )


if __name__ == "__main__":
    main()
