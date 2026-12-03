"""Unit and integration tests for TinyLM text generation (Phase 8)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import torch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from generation.generator import GenerationConfig, TinyLMGenerator, load_inference_artifacts  # noqa: E402
from generation.sampler import sample_next_token  # noqa: E402


BEST_CKPT = PROJECT_ROOT / "checkpoints" / "best.pt"
VOCAB_PATH = PROJECT_ROOT / "tokenizer" / "char_vocab.json"


class TestTextGeneration(unittest.TestCase):
    """Comprehensive CPU-only verification suite for Phase 8 generation."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = TinyLMGenerator.from_checkpoint(BEST_CKPT, VOCAB_PATH, device="cpu")

    def test_01_checkpoint_loading(self) -> None:
        model, tok, payload = load_inference_artifacts(BEST_CKPT, VOCAB_PATH, device="cpu")
        self.assertEqual(payload["step"], 1000)
        self.assertEqual(model.config.vocab_size, 94)
        self.assertEqual(tok.get_vocab_size(), 94)

    def test_02_tokenizer_loading(self) -> None:
        tok = self.generator.tokenizer
        self.assertEqual(tok.pad_id, 0)
        self.assertEqual(tok.unk_id, 1)
        self.assertEqual(tok.bos_id, 2)
        self.assertEqual(tok.eos_id, 3)

    def test_03_vocabulary_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_vocab = Path(tmp) / "bad_vocab.json"
            payload = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
            payload["token_to_id"]["<EXTRA>"] = payload["vocab_size"]
            payload["id_to_token"][str(payload["vocab_size"])] = "<EXTRA>"
            payload["vocab_size"] += 1
            bad_vocab.write_text(json.dumps(payload), encoding="utf-8")

            with self.assertRaises(ValueError):
                load_inference_artifacts(BEST_CKPT, bad_vocab, device="cpu")

    def test_04_model_evaluation_mode(self) -> None:
        self.assertFalse(self.generator.model.training)

    def test_05_greedy_generation(self) -> None:
        res_a = self.generator.generate(
            "Once upon a time",
            max_new_tokens=30,
            greedy=True,
            seed=1,
        )
        res_b = self.generator.generate(
            "Once upon a time",
            max_new_tokens=30,
            greedy=True,
            seed=999,
        )
        self.assertEqual(res_a.generated_token_ids, res_b.generated_token_ids)
        self.assertTrue(res_a.full_text.startswith("Once upon a time"))
        forbidden = {
            self.generator.tokenizer.pad_id,
            self.generator.tokenizer.unk_id,
            self.generator.tokenizer.bos_id,
        }
        self.assertTrue(forbidden.isdisjoint(set(res_a.generated_token_ids)))

    def test_06_temperature_sampling(self) -> None:
        res = self.generator.generate(
            "A little girl",
            max_new_tokens=25,
            temperature=0.8,
            top_k=None,
            top_p=None,
            seed=42,
        )
        self.assertGreater(res.num_generated_tokens, 0)
        self.assertLessEqual(res.num_generated_tokens, 25)

    def test_07_top_k_sampling(self) -> None:
        logits = torch.full((10,), -100.0)
        logits[4] = 5.0
        logits[5] = 4.0
        logits[6] = 3.0
        gen = torch.Generator(device="cpu").manual_seed(42)
        sampled = {
            sample_next_token(logits, temperature=1.0, top_k=2, top_p=None, generator=gen)
            for _ in range(30)
        }
        self.assertTrue(sampled.issubset({4, 5}))

    def test_08_top_p_sampling(self) -> None:
        logits = torch.tensor([-100.0, -100.0, -100.0, -100.0, 10.0, 0.0, -5.0, -10.0])
        gen = torch.Generator(device="cpu").manual_seed(42)
        sampled = {
            sample_next_token(logits, temperature=1.0, top_k=None, top_p=0.5, generator=gen)
            for _ in range(20)
        }
        self.assertEqual(sampled, {4})

    def test_09_combined_sampling_and_special_token_masking(self) -> None:
        # Even if PAD/UNK/BOS have huge logits, sampler must never output them.
        logits = torch.zeros(10)
        logits[0] = 100.0  # PAD
        logits[1] = 100.0  # UNK
        logits[2] = 100.0  # BOS
        logits[4] = 1.0
        tok_id = sample_next_token(
            logits,
            temperature=0.8,
            top_k=40,
            top_p=0.9,
            greedy=True,
            banned_token_ids=(0, 1, 2),
        )
        self.assertEqual(tok_id, 4)

        res = self.generator.generate(
            "One day, a small rabbit",
            max_new_tokens=30,
            temperature=0.8,
            top_k=40,
            top_p=0.9,
            seed=42,
        )
        self.assertTrue(res.full_text.startswith("One day, a small rabbit"))

    def test_10_eos_stopping(self) -> None:
        eos_id = self.generator.tokenizer.eos_id
        vocab_size = self.generator.tokenizer.get_vocab_size()

        def fake_forward(input_ids: torch.Tensor) -> torch.Tensor:
            b, t = input_ids.shape
            out = torch.full((b, t, vocab_size), -50.0)
            # Emit letter 'a' on step 1 (when prompt len == 2), then EOS on step 2 (len == 3).
            if t == 2:
                out[:, -1, self.generator.tokenizer.token_to_id["a"]] = 20.0
            else:
                out[:, -1, eos_id] = 20.0
            return out

        with patch.object(self.generator.model, "forward", side_effect=fake_forward):
            res = self.generator.generate("Hi", max_new_tokens=20, greedy=True)

        self.assertTrue(res.stopped_on_eos)
        self.assertEqual(res.num_generated_tokens, 1)
        self.assertEqual(res.full_text, "Hia")

    def test_11_max_token_limit(self) -> None:
        res = self.generator.generate(
            "There was a little boy",
            max_new_tokens=12,
            temperature=0.8,
            top_k=40,
            top_p=0.9,
            seed=42,
        )
        self.assertLessEqual(res.num_generated_tokens, 12)
        self.assertEqual(len(res.generated_token_ids), res.num_generated_tokens)

    def test_12_context_window_enforcement(self) -> None:
        long_prompt = "Once upon a time " * 12  # 204 chars > context_length 128
        self.assertGreater(len(self.generator.tokenizer.encode(long_prompt)), 128)
        res = self.generator.generate(long_prompt, max_new_tokens=10, greedy=True)
        self.assertTrue(res.full_text.startswith(long_prompt))
        self.assertLessEqual(res.num_generated_tokens, 10)

    def test_13_invalid_prompt_handling(self) -> None:
        with self.assertRaises(ValueError):
            self.generator.generate("")
        with self.assertRaises(TypeError):
            self.generator.generate(123)  # type: ignore[arg-type]

    def test_14_invalid_temperature_handling(self) -> None:
        for bad_temp in (0.0, -0.5, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                self.generator.generate("Once", temperature=bad_temp)

    def test_15_invalid_top_k_and_top_p_handling(self) -> None:
        for bad_k in (0, -5, True):
            with self.assertRaises(ValueError):
                self.generator.generate("Once", top_k=bad_k)  # type: ignore[arg-type]

        for bad_p in (0.0, -0.1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                self.generator.generate("Once", top_p=bad_p)

    def test_16_deterministic_generation_with_fixed_seed(self) -> None:
        r1 = self.generator.generate("In a beautiful forest", max_new_tokens=40, seed=42)
        r2 = self.generator.generate("In a beautiful forest", max_new_tokens=40, seed=42)
        self.assertEqual(r1.generated_token_ids, r2.generated_token_ids)
        self.assertEqual(r1.full_text, r2.full_text)

    def test_17_cpu_execution(self) -> None:
        for p in self.generator.model.parameters():
            self.assertEqual(p.device.type, "cpu")
            self.assertEqual(p.dtype, torch.float32)
        with self.assertRaises(ValueError):
            GenerationConfig(device="cuda").validate()

    def test_18_model_weights_unchanged_after_generation(self) -> None:
        before = {k: v.detach().clone() for k, v in self.generator.model.state_dict().items()}
        self.generator.generate("Once upon a time", max_new_tokens=20, seed=42)
        self.generator.generate("A little girl", max_new_tokens=20, greedy=True)
        for k, v in self.generator.model.state_dict().items():
            self.assertTrue(torch.equal(before[k], v), f"Weight modified during generation: {k}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
