"""Unit and integration tests for CharacterTokenizer (Phase 4)."""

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

from tokenizer.char_tokenizer import (  # noqa: E402
    BOS_TOKEN,
    EOS_TOKEN,
    PAD_TOKEN,
    SPECIAL_TOKENS,
    UNK_TOKEN,
    CharacterTokenizer,
    load_training_texts,
)


TRAIN_PATH = PROJECT_ROOT / "data" / "processed" / "train.jsonl"
VAL_PATH = PROJECT_ROOT / "data" / "processed" / "validation.jsonl"
VOCAB_PATH = PROJECT_ROOT / "tokenizer" / "char_vocab.json"


class TestCharacterTokenizer(unittest.TestCase):
    """Test suite covering all Phase 4 CharacterTokenizer requirements."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.train_texts = load_training_texts(TRAIN_PATH)
        cls.val_texts = load_training_texts(VAL_PATH)
        cls.tokenizer = CharacterTokenizer.load(VOCAB_PATH)

    def test_01_vocabulary_construction(self) -> None:
        tok = CharacterTokenizer()
        tok.build_vocab(["Hello, world!", "TinyLM 123\n"])
        self.assertEqual(tok.observed_char_count, len(set("Hello, world!TinyLM 123\n")))
        self.assertEqual(tok.get_vocab_size(), len(SPECIAL_TOKENS) + tok.observed_char_count)
        for idx, special in enumerate(SPECIAL_TOKENS):
            self.assertEqual(tok.token_to_id[special], idx)
            self.assertEqual(tok.id_to_token[idx], special)

    def test_02_deterministic_vocabulary_ids(self) -> None:
        sample = self.train_texts[:200]
        tok_a = CharacterTokenizer()
        tok_a.build_vocab(sample)

        tok_b = CharacterTokenizer()
        tok_b.build_vocab(list(reversed(sample)))

        self.assertEqual(tok_a.token_to_id, tok_b.token_to_id)
        self.assertEqual(tok_a.id_to_token, tok_b.id_to_token)

    def test_03_encode_known_sentence(self) -> None:
        sentence = "Once upon a time, Tim had 2 cats."
        ids = self.tokenizer.encode(sentence)
        self.assertEqual(len(ids), len(sentence))
        self.assertTrue(all(isinstance(i, int) and i >= len(SPECIAL_TOKENS) for i in ids))
        self.assertNotIn(self.tokenizer.unk_id, ids)

        ids_with_bounds = self.tokenizer.encode(sentence, add_bos=True, add_eos=True)
        self.assertEqual(ids_with_bounds[0], self.tokenizer.bos_id)
        self.assertEqual(ids_with_bounds[-1], self.tokenizer.eos_id)
        self.assertEqual(ids_with_bounds[1:-1], ids)

    def test_04_decode_encoded_text(self) -> None:
        sample_story = self.train_texts[0]
        ids = self.tokenizer.encode(sample_story)
        decoded = self.tokenizer.decode(ids)
        self.assertEqual(decoded, sample_story)

        wrapped_ids = [self.tokenizer.bos_id, *ids, self.tokenizer.eos_id, self.tokenizer.pad_id]
        self.assertEqual(self.tokenizer.decode(wrapped_ids, skip_special_tokens=True), sample_story)

    def test_05_roundtrip_known_characters_dataset(self) -> None:
        for story in self.train_texts[:100]:
            encoded = self.tokenizer.encode(story)
            self.assertNotIn(self.tokenizer.unk_id, encoded)
            self.assertEqual(self.tokenizer.decode(encoded), story)

        for story in self.val_texts[:50]:
            encoded = self.tokenizer.encode(story)
            if self.tokenizer.unk_id not in encoded:
                self.assertEqual(self.tokenizer.decode(encoded), story)

    def test_06_unknown_character_handling(self) -> None:
        unseen_text = "Hi ★ 😀 Ω"
        ids = self.tokenizer.encode(unseen_text)
        self.assertEqual(len(ids), len(unseen_text))
        self.assertEqual(ids[0], self.tokenizer.token_to_id["H"])
        self.assertEqual(ids[1], self.tokenizer.token_to_id["i"])
        self.assertEqual(ids[2], self.tokenizer.token_to_id[" "])
        self.assertEqual(ids[3], self.tokenizer.unk_id)
        self.assertEqual(ids[5], self.tokenizer.unk_id)
        self.assertEqual(ids[7], self.tokenizer.unk_id)

        decoded = self.tokenizer.decode(ids)
        self.assertEqual(decoded, f"Hi {UNK_TOKEN} {UNK_TOKEN} {UNK_TOKEN}")

    def test_07_empty_string_behavior(self) -> None:
        self.assertEqual(self.tokenizer.encode(""), [])
        self.assertEqual(self.tokenizer.decode([]), "")
        self.assertEqual(
            self.tokenizer.encode("", add_bos=True, add_eos=True),
            [self.tokenizer.bos_id, self.tokenizer.eos_id],
        )

    def test_08_whitespace_preservation(self) -> None:
        whitespace_text = "Line one.\n  Line two.\n\nEnd.  "
        ids = self.tokenizer.encode(whitespace_text)
        self.assertNotIn(self.tokenizer.unk_id, ids)
        self.assertEqual(self.tokenizer.decode(ids), whitespace_text)

    def test_09_punctuation_and_case_preservation(self) -> None:
        punct_text = "Wait! \"Is Tim's cat $5?\" Yes: A-Z; a-z."
        ids = self.tokenizer.encode(punct_text)
        self.assertNotIn(self.tokenizer.unk_id, ids)
        self.assertEqual(self.tokenizer.decode(ids), punct_text)

    def test_10_save_and_reload_including_fresh_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            save_path = Path(tmpdir) / "temp_vocab.json"
            self.tokenizer.save(save_path)
            reloaded = CharacterTokenizer.load(save_path)

            self.assertEqual(reloaded.token_to_id, self.tokenizer.token_to_id)
            self.assertEqual(reloaded.id_to_token, self.tokenizer.id_to_token)
            self.assertEqual(reloaded.get_vocab_size(), self.tokenizer.get_vocab_size())

            sample = self.train_texts[1]
            self.assertEqual(reloaded.encode(sample), self.tokenizer.encode(sample))

            probe = (
                "import sys; sys.path.insert(0, r'" + str(PROJECT_ROOT) + "'); "
                "from tokenizer.char_tokenizer import CharacterTokenizer; "
                "t = CharacterTokenizer.load(r'" + str(VOCAB_PATH) + "'); "
                "s = 'Once upon a time.'; "
                "ids = t.encode(s); "
                "assert t.decode(ids) == s; "
                "print(t.get_vocab_size(), len(ids))"
            )
            result = subprocess.run(
                [sys.executable, "-c", probe],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn(str(self.tokenizer.get_vocab_size()), result.stdout)

    def test_11_vocab_size_consistency(self) -> None:
        payload = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
        vocab_size = self.tokenizer.get_vocab_size()
        self.assertEqual(vocab_size, len(self.tokenizer.token_to_id))
        self.assertEqual(vocab_size, len(self.tokenizer.id_to_token))
        self.assertEqual(vocab_size, len(SPECIAL_TOKENS) + self.tokenizer.observed_char_count)
        self.assertEqual(vocab_size, payload["vocab_size"])
        self.assertEqual(set(self.tokenizer.id_to_token.keys()), set(range(vocab_size)))

    def test_12_validation_only_chars_excluded(self) -> None:
        # 1) Verify saved char_vocab.json matches building on train.jsonl alone.
        train_only_tok = CharacterTokenizer()
        train_only_tok.build_vocab(self.train_texts)
        self.assertEqual(self.tokenizer.token_to_id, train_only_tok.token_to_id)
        self.assertFalse(self.tokenizer.metadata.get("validation_used_for_vocab", True))

        # 2) Verify synthetic validation-only characters never enter vocab.
        synth_train = ["abc def."]
        synth_val = ["abc § Ω ★"]
        tok = CharacterTokenizer()
        tok.build_vocab(synth_train)

        for ch in ("§", "Ω", "★"):
            self.assertNotIn(ch, tok.token_to_id)
        val_ids = tok.encode(synth_val[0])
        self.assertEqual(val_ids.count(tok.unk_id), 3)
        self.assertEqual(tok.decode(val_ids), f"abc {UNK_TOKEN} {UNK_TOKEN} {UNK_TOKEN}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
