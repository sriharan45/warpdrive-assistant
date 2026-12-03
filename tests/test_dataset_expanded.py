"""Validation tests for Phase 9 curated expanded dataset and story-boundary safety."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random
import re
import sys
import tempfile
import unittest

import torch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.prepare_expanded_dataset import (  # noqa: E402
    HTML_TAG_RE,
    METADATA_PREFIXES,
    MOJIBAKE_CHARS,
    URL_RE,
    clean_story_text,
    normalized_fingerprint,
)
from tokenizer.char_tokenizer import CharacterTokenizer  # noqa: E402
from training.dataset import NextTokenDataset  # noqa: E402


EXPANDED_RAW = PROJECT_ROOT / "data" / "expanded" / "raw" / "tinystories_expanded.jsonl"
EXPANDED_TRAIN = PROJECT_ROOT / "data" / "expanded" / "processed" / "train.jsonl"
EXPANDED_VAL = PROJECT_ROOT / "data" / "expanded" / "processed" / "validation.jsonl"
EXPANDED_MANIFEST = PROJECT_ROOT / "data" / "expanded" / "processed" / "dataset_manifest.json"
EXPANDED_STATS = PROJECT_ROOT / "data" / "expanded" / "processed" / "dataset_statistics.json"
VOCAB_PATH = PROJECT_ROOT / "tokenizer" / "char_vocab.json"

BASELINE_HASHES = {
    PROJECT_ROOT / "data/raw/tinystories_subset.jsonl": "8c5c6260c1aa5e09fa6899e0e5851b853afb780d7917a6b872d2c6a877200723",
    PROJECT_ROOT / "data/processed/train.jsonl": "45489a68ccbf7d416f65d98bdb6de5012d76a35a416046ef4c98c524bc7c4a41",
    PROJECT_ROOT / "data/processed/validation.jsonl": "4bf3a41270a0a82a7ba62e696c182f5cef2bad5c4f9f841459d9b4aa297851b9",
    PROJECT_ROOT / "data/processed/dataset_manifest.json": "43412b1b7eec5d335bea88014b552469a9f831c7a2b2b86743ed7e53ec314eeb",
    PROJECT_ROOT / "data/processed/dataset_statistics.json": "f7b75a2b17a57329f9ce0f1c189516c13df40d3febf6c2be6f45e3348a0d59af",
    PROJECT_ROOT / "checkpoints/best.pt": "074ab51bd0d237ea3cfdb59680c16ff603a96eaf172c1bb78d4e337bb9261c79",
    PROJECT_ROOT / "checkpoints/latest.pt": "913e6ad9626dfedc45cd8b8bff5e6c9daa0f3a9751fb9ab772ab8ede457a028d",
    PROJECT_ROOT / "tokenizer/char_vocab.json": "0cfa2458b413e89487feccb62862ad17780a75cbed06d319f13b4c99fc77ab5d",
}


class TestExpandedDatasetAndBoundaries(unittest.TestCase):
    """Covers all 13 Phase 9 validation test requirements."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_records = [
            json.loads(line) for line in EXPANDED_RAW.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        cls.train_records = [
            json.loads(line) for line in EXPANDED_TRAIN.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        cls.val_records = [
            json.loads(line) for line in EXPANDED_VAL.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        cls.manifest = json.loads(EXPANDED_MANIFEST.read_text(encoding="utf-8"))
        cls.stats = json.loads(EXPANDED_STATS.read_text(encoding="utf-8"))
        cls.tokenizer = CharacterTokenizer.load(VOCAB_PATH)

    def test_01_target_record_counts(self) -> None:
        self.assertEqual(len(self.raw_records), 16500)
        self.assertEqual(len(self.train_records), 15000)
        self.assertEqual(len(self.val_records), 1500)

    def test_02_unique_ids(self) -> None:
        train_ids = {r["id"] for r in self.train_records}
        val_ids = {r["id"] for r in self.val_records}
        self.assertEqual(len(train_ids), 15000)
        self.assertEqual(len(val_ids), 1500)
        self.assertTrue(train_ids.isdisjoint(val_ids))

    def test_03_unique_story_text(self) -> None:
        train_texts = {r["text"] for r in self.train_records}
        val_texts = {r["text"] for r in self.val_records}
        self.assertEqual(len(train_texts), 15000)
        self.assertEqual(len(val_texts), 1500)

        train_fps = {normalized_fingerprint(r["text"]) for r in self.train_records}
        val_fps = {normalized_fingerprint(r["text"]) for r in self.val_records}
        self.assertEqual(len(train_fps), 15000)
        self.assertEqual(len(val_fps), 1500)
        self.assertTrue(train_fps.isdisjoint(val_fps))

    def test_04_train_validation_separation(self) -> None:
        train_texts = {r["text"] for r in self.train_records}
        val_texts = {r["text"] for r in self.val_records}
        self.assertEqual(len(train_texts & val_texts), 0)
        self.assertEqual(self.stats["overlap_audit"]["expanded_train_val_overlap"], 0)

        baseline_train = {
            json.loads(line)["text"]
            for line in (PROJECT_ROOT / "data/processed/train.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        baseline_val = {
            json.loads(line)["text"]
            for line in (PROJECT_ROOT / "data/processed/validation.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        self.assertEqual(len(val_texts & baseline_train), 0)
        self.assertEqual(len(val_texts & baseline_val), 0)
        self.assertEqual(self.stats["overlap_audit"]["expanded_val_in_baseline_train"], 0)
        self.assertEqual(self.stats["overlap_audit"]["expanded_val_in_baseline_val"], 0)

    def test_05_baseline_preservation(self) -> None:
        for path, expected_sha in BASELINE_HASHES.items():
            self.assertTrue(path.is_file(), f"Missing preserved file: {path}")
            actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(actual_sha, expected_sha, f"Baseline file altered: {path}")

    def test_06_utf8_validity(self) -> None:
        for path in (EXPANDED_RAW, EXPANDED_TRAIN, EXPANDED_VAL):
            decoded = path.read_bytes().decode("utf-8", errors="strict")
            self.assertNotIn("\ufffd", decoded)

    def test_07_jsonl_schema(self) -> None:
        id_re = re.compile(r"^tinystories_train_\d{6}$")
        for split_name, records in (
            ("raw", self.raw_records),
            ("train", self.train_records),
            ("validation", self.val_records),
        ):
            for idx, rec in enumerate(records):
                self.assertEqual(set(rec.keys()), {"id", "text"}, f"{split_name}[{idx}] bad keys")
                self.assertRegex(rec["id"], id_re)
                self.assertIsInstance(rec["text"], str)
                self.assertTrue(rec["text"].strip(), f"{split_name}[{idx}] empty text")

    def test_08_manifest_hashes(self) -> None:
        for key, path, expected_count in (
            ("raw_expanded", EXPANDED_RAW, 16500),
            ("train", EXPANDED_TRAIN, 15000),
            ("validation", EXPANDED_VAL, 1500),
        ):
            entry = self.manifest["files"][key]
            self.assertEqual(entry["record_count"], expected_count)
            self.assertEqual(entry["size_bytes"], path.stat().st_size)
            actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(entry["sha256"], actual_sha)

    def test_09_reproducibility_with_seed_42(self) -> None:
        # 1) Expanded training split remains byte-for-byte identical to Phase 9.
        preserved_train_sha = "dfa9643a4fa4d8370b2a3f7b2c3ead2f1d792112ea7694ffe621cb4248fa30bc"
        self.assertEqual(self.manifest["files"]["train"]["sha256"], preserved_train_sha)

        # 2) Raw expanded file aligns 1-to-1 with cleaned train + validation records.
        raw_by_id = {r["id"]: clean_story_text(r["text"]) for r in self.raw_records}
        self.assertEqual(len(raw_by_id), 16500)
        processed_by_id = {r["id"]: r["text"] for r in self.train_records + self.val_records}
        self.assertEqual(raw_by_id, processed_by_id)

        # 3) Manifest records exact deterministic seed and independence counts.
        self.assertEqual(self.manifest["random_seed"], 42)
        self.assertEqual(self.manifest["validation_independence"]["kept_from_initial_split"], 1081)
        self.assertEqual(self.manifest["validation_independence"]["replaced_baseline_overlaps"], 419)
        self.assertEqual(self.manifest["validation_independence"]["replacement_stories_added"], 419)

    def test_10_existing_tokenizer_compatibility(self) -> None:
        vocab_size = self.tokenizer.get_vocab_size()
        self.assertEqual(vocab_size, 94)
        unk_count = 0
        for rec in self.train_records[:300] + self.val_records[:100]:
            ids = self.tokenizer.encode(rec["text"])
            self.assertTrue(all(0 <= tid < vocab_size for tid in ids))
            unk_count += ids.count(self.tokenizer.unk_id)
        # Verify audit stats match reality: unseen chars are rare and mapped to <UNK>.
        self.assertEqual(self.stats["tokenizer_compatibility_audit"]["unk_token_id"], 1)
        self.assertLessEqual(unk_count, 11)

    def test_11_no_accidental_metadata_or_corruption(self) -> None:
        for rec in self.train_records + self.val_records:
            text = rec["text"]
            lower_start = text.lstrip().lower()
            self.assertFalse(any(lower_start.startswith(p) for p in METADATA_PREFIXES))
            self.assertIsNone(HTML_TAG_RE.search(text))
            self.assertIsNone(URL_RE.search(text))
            self.assertFalse(any(ch in MOJIBAKE_CHARS for ch in text))

    def test_12_no_cross_story_token_transitions(self) -> None:
        story_a = "A" * 150
        story_b = "B" * 150
        a_id = self.tokenizer.token_to_id["A"]
        b_id = self.tokenizer.token_to_id["B"]
        eos_id = self.tokenizer.eos_id

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stories.jsonl"
            path.write_text(
                json.dumps({"id": "s1", "text": story_a}) + "\n"
                + json.dumps({"id": "s2", "text": story_b}) + "\n",
                encoding="utf-8",
            )
            ds = NextTokenDataset(path, self.tokenizer, context_length=128)
            # Each 151-token story yields 151 - 128 = 23 windows -> 46 total windows.
            self.assertEqual(len(ds), 46)

            for idx in range(len(ds)):
                x_slice, y_slice = ds.get_window(idx)
                x_set = set(x_slice)
                y_set = set(y_slice)
                # Input never contains <EOS>, and never mixes story A and story B tokens.
                self.assertNotIn(eos_id, x_set)
                self.assertFalse(a_id in x_set and b_id in x_set)
                self.assertFalse(a_id in y_set and b_id in y_set)
                if eos_id in y_set:
                    self.assertEqual(y_slice[-1], eos_id)
                    self.assertEqual(list(y_slice).count(eos_id), 1)

    def test_13_story_boundary_handling_on_expanded_dataset(self) -> None:
        val_ds = NextTokenDataset(EXPANDED_VAL, self.tokenizer, context_length=128)
        self.assertEqual(val_ds.story_count, 1500)
        self.assertEqual(val_ds.short_stories_skipped, 0)

        gen = torch.Generator(device="cpu").manual_seed(42)
        x, y = val_ds.sample_batch(batch_size=16, generator=gen)
        self.assertEqual(x.shape, (16, 128))
        self.assertEqual(y.shape, (16, 128))
        self.assertTrue(torch.equal(x[:, 1:], y[:, :-1]))
        self.assertFalse((x == self.tokenizer.eos_id).any().item())


if __name__ == "__main__":
    unittest.main(verbosity=2)
