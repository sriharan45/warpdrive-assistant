"""Unit and integration tests for the experimental BPETokenizer (Phase 11)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tokenizer.bpe_tokenizer import (  # noqa: E402
    SPECIAL_TOKENS,
    UNK_TOKEN,
    BPETokenizer,
    load_texts_from_jsonl,
)


EXP_TRAIN = PROJECT_ROOT / "data" / "expanded" / "processed" / "train.jsonl"
EXP_VAL = PROJECT_ROOT / "data" / "expanded" / "processed" / "validation.jsonl"
BPE_VOCAB = PROJECT_ROOT / "tokenizer" / "bpe_vocab.json"
BPE_MERGES = PROJECT_ROOT / "tokenizer" / "bpe_merges.txt"


class TestBPETokenizer(unittest.TestCase):
    """Covers all 12 Phase 11 BPE tokenizer test requirements."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.train_texts = load_texts_from_jsonl(EXP_TRAIN)
        cls.val_texts = load_texts_from_jsonl(EXP_VAL)
        cls.bpe_512 = BPETokenizer.load(BPE_VOCAB, BPE_MERGES)

    def test_01_vocabulary_construction(self) -> None:
        tok = BPETokenizer()
        tok.train(["Once upon a time, Tim played.", "Once upon a time, Lily smiled."], vocab_size=36)
        self.assertEqual(tok.get_vocab_size(), 36)
        self.assertGreater(len(tok.merges), 0)
        self.assertEqual(len(tok.token_to_id), len(tok.id_to_token))

    def test_02_deterministic_training(self) -> None:
        sample = self.train_texts[:300]
        tok_a = BPETokenizer()
        tok_a.train(sample, vocab_size=128, seed=42)

        tok_b = BPETokenizer()
        tok_b.train(list(reversed(sample)), vocab_size=128, seed=42)

        self.assertEqual(tok_a.token_to_id, tok_b.token_to_id)
        self.assertEqual(tok_a.merges, tok_b.merges)

    def test_03_encoding(self) -> None:
        text = "Once upon a time, Tim saw a dog."
        ids = self.bpe_512.encode(text)
        self.assertLess(len(ids), len(text))
        self.assertTrue(all(isinstance(i, int) and 0 <= i < self.bpe_512.get_vocab_size() for i in ids))

        wrapped = self.bpe_512.encode(text, add_bos=True, add_eos=True)
        self.assertEqual(wrapped[0], self.bpe_512.bos_id)
        self.assertEqual(wrapped[-1], self.bpe_512.eos_id)
        self.assertEqual(wrapped[1:-1], ids)

    def test_04_decoding(self) -> None:
        text = "Once upon a time\n\nTim smiled!"
        ids = self.bpe_512.encode(text)
        self.assertEqual(self.bpe_512.decode(ids), text)
        wrapped = [self.bpe_512.bos_id, *ids, self.bpe_512.eos_id, self.bpe_512.pad_id]
        self.assertEqual(self.bpe_512.decode(wrapped, skip_special_tokens=True), text)

    def test_05_roundtrip_reconstruction(self) -> None:
        for story in self.train_texts[:100]:
            ids = self.bpe_512.encode(story)
            if self.bpe_512.unk_id not in ids:
                self.assertEqual(self.bpe_512.decode(ids), story)

        for story in self.val_texts[:50]:
            ids = self.bpe_512.encode(story)
            if self.bpe_512.unk_id not in ids:
                self.assertEqual(self.bpe_512.decode(ids), story)

    def test_06_special_tokens(self) -> None:
        ids = [self.bpe_512.pad_id, self.bpe_512.unk_id, self.bpe_512.bos_id, self.bpe_512.eos_id]
        self.assertEqual(ids, [0, 1, 2, 3])
        self.assertEqual(len(set(ids)), len(SPECIAL_TOKENS))

    def test_07_unknown_input_handling(self) -> None:
        unseen = "Tim saw \u2605 and \u03a9!"
        ids = self.bpe_512.encode(unseen)
        self.assertEqual(ids.count(self.bpe_512.unk_id), 2)
        self.assertEqual(self.bpe_512.decode(ids), f"Tim saw {UNK_TOKEN} and {UNK_TOKEN}!")

    def test_08_save_and_reload_including_fresh_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v_path = Path(tmp) / "v.json"
            m_path = Path(tmp) / "m.txt"
            self.bpe_512.save(v_path, m_path)
            reloaded = BPETokenizer.load(v_path, m_path)
            self.assertEqual(reloaded.token_to_id, self.bpe_512.token_to_id)
            self.assertEqual(reloaded.merges, self.bpe_512.merges)

            sample = "Once upon a time, a little girl smiled."
            self.assertEqual(reloaded.encode(sample), self.bpe_512.encode(sample))

        probe = (
            "import sys; sys.path.insert(0, r'" + str(PROJECT_ROOT) + "'); "
            "from tokenizer.bpe_tokenizer import BPETokenizer; "
            "t = BPETokenizer.load(r'" + str(BPE_VOCAB) + "', r'" + str(BPE_MERGES) + "'); "
            "s = 'Once upon a time.'; "
            "assert t.decode(t.encode(s)) == s; "
            "print(t.get_vocab_size())"
        )
        res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
        self.assertEqual(res.stdout.strip(), "512")

    def test_09_validation_data_isolation(self) -> None:
        self.assertFalse(self.bpe_512.metadata.get("validation_used_for_vocab", True))

        tok = BPETokenizer()
        tok.train(["hello world", "hello there"], vocab_size=20)
        for ch in ("\u00a7", "\u2605", "\u03a9"):
            self.assertNotIn(ch, tok.token_to_id)
        ids = tok.encode("hello \u00a7 \u2605")
        self.assertEqual(ids.count(tok.unk_id), 2)

    def test_10_unicode_preservation(self) -> None:
        unicode_texts = ["caf\u00e9 \u2615 na\u00efve \u2014 \u201chello\u201d", "caf\u00e9 \u2615"]
        tok = BPETokenizer()
        tok.train(unicode_texts, vocab_size=30)
        with tempfile.TemporaryDirectory() as tmp:
            v_path, m_path = tok.save(Path(tmp) / "u_vocab.json", Path(tmp) / "u_merges.txt")
            reloaded = BPETokenizer.load(v_path, m_path)
            for s in unicode_texts:
                self.assertEqual(reloaded.decode(reloaded.encode(s)), s)

    def test_11_vocabulary_size_constraints(self) -> None:
        subset = self.train_texts[:500]
        for target in (128, 256, 512):
            tok = BPETokenizer()
            tok.train(subset, vocab_size=target, seed=42)
            self.assertEqual(tok.get_vocab_size(), target)
            self.assertEqual(len(tok.merges), target - len(SPECIAL_TOKENS) - tok.base_char_count)

        # Reject vocab_size smaller than base character set + special tokens.
        tok_small = BPETokenizer()
        with self.assertRaises(ValueError):
            tok_small.train(subset, vocab_size=10)

        # Tiny corpus stops gracefully when no pair occurs >= 2 times.
        tok_tiny = BPETokenizer()
        tok_tiny.train(["abc def"], vocab_size=100)
        self.assertLess(tok_tiny.get_vocab_size(), 100)
        self.assertEqual(len(tok_tiny.merges), 0)

    def test_12_empty_and_malformed_input_handling(self) -> None:
        self.assertEqual(self.bpe_512.encode(""), [])
        self.assertEqual(self.bpe_512.decode([]), "")
        with self.assertRaises(TypeError):
            self.bpe_512.encode(123)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            BPETokenizer().train([], vocab_size=100)
        with self.assertRaises(ValueError):
            self.bpe_512.decode([99999])
        with self.assertRaises(TypeError):
            self.bpe_512.decode(["bad"])  # type: ignore[list-item]


if __name__ == "__main__":
    unittest.main(verbosity=2)
