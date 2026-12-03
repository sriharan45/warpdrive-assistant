# Data Directory

This directory contains TinyLM dataset acquisition scripts, raw subsets, and processed splits. Actual dataset files inside `raw/` and `processed/` are excluded from Git via `.gitignore`.

## Dataset Source & Attribution

- **Dataset:** [`roneneldan/TinyStories`](https://huggingface.co/datasets/roneneldan/TinyStories)
- **License:** `cdla-sharing-1.0` (Community Data License Agreement – Sharing, Version 1.0)
- **Attribution:** Ronen Eldan & Yuanzhi Li (2023), *"TinyStories: How Small Can Language Models Be and Still Speak Coherent English?"* ([arXiv:2305.07759](https://arxiv.org/abs/2305.07759))
- **Source Split & Format:** `train` split (Parquet), `text` field (`string`)
- **Access Date:** `2026-12-02`

## Directory & File Descriptions

- `prepare_dataset.py` — Streams records from the Hugging Face `train` split without downloading the full dataset, stops after collecting 5,000 valid unique stories, cleans/deduplicates text, and performs a deterministic 4,500 / 500 train/validation split using seed `42`.
- `raw/tinystories_subset.jsonl` — 5,000 collected stories preserving original uncleaned text (`{"id": ..., "text": ...}`).
- `processed/train.jsonl` — 4,500 cleaned, deduplicated training stories (`{"id": ..., "text": ...}`).
- `processed/validation.jsonl` — 500 cleaned, deduplicated validation stories (`{"id": ..., "text": ...}`).
- `processed/dataset_manifest.json` — Dataset source metadata, schema, record counts, file sizes, and SHA-256 checksums.
- `processed/dataset_statistics.json` — Detailed collection, cleaning, split, character-length, and timing statistics.

## Reproducibility & Preparation Instructions

Run from the repository root (`C:\TinyLM`) using the project virtual environment:

```powershell
.\.venv\Scripts\python.exe data\prepare_dataset.py --seed 42
```

### Reproducibility Guarantees

1. **Deterministic stream order:** Reads sequentially from `roneneldan/TinyStories` (`train` split) in streaming mode and stops immediately at 5,000 valid unique stories.
2. **Deterministic cleaning & deduplication:** Normalizes `\r\n` / `\r` line endings to `\n`, trims outer whitespace, removes empty records, and removes exact duplicates while preserving story content and short stories.
3. **Stable record IDs:** Assigns deterministic IDs (`tinystories_train_XXXXXX`) tied to the source stream index.
4. **Fixed random seed:** Shuffles and splits (4,500 train / 500 validation) with `random.Random(42)`.

## Phase 9: Curated Expanded Dataset (`data/expanded/`)

The baseline dataset above (`5,000` stories) is preserved unmodified. A separate curated expansion (`16,500` unique stories) lives under `data/expanded/`:

- `prepare_expanded_dataset.py` — Streams `roneneldan/TinyStories` (`train` split), filters out encoding-corrupted/mojibake records, HTML/URLs, metadata, short fragments (`<128` chars or `<20` words), length outliers (`>4,000` chars), non-English/malformed records, and exact/near duplicates, then splits reproducibly (`seed=42`) into `15,000` training and `1,500` validation stories.
- `expanded/raw/tinystories_expanded.jsonl` — `16,500` accepted raw stories.
- `expanded/processed/train.jsonl` — `15,000` cleaned training stories.
- `expanded/processed/validation.jsonl` — `1,500` cleaned validation stories.
- `expanded/processed/dataset_manifest.json` — Metadata, selection criteria, rejection counts, and SHA-256 checksums.
- `expanded/processed/dataset_statistics.json` — Length distributions, character counts, baseline overlap audit, and 94-token vocabulary compatibility audit.

To reproduce the expanded dataset:

```powershell
.\.venv\Scripts\python.exe data\prepare_expanded_dataset.py --seed 42
```
