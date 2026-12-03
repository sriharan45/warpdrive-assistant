"""Unit and integration tests for the TinyLM decoder-only Transformer (Phase 5)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

import torch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from model.tinylm import TinyLM, TinyLMConfig, load_vocab_size  # noqa: E402
from tokenizer.char_tokenizer import CharacterTokenizer, load_training_texts  # noqa: E402


CONFIG_PATH = PROJECT_ROOT / "configs" / "baseline.json"
VOCAB_PATH = PROJECT_ROOT / "tokenizer" / "char_vocab.json"
TRAIN_PATH = PROJECT_ROOT / "data" / "processed" / "train.jsonl"


class TestTinyLM(unittest.TestCase):
    """Comprehensive CPU-only verification suite for TinyLM architecture."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.config = TinyLMConfig.from_project_files(CONFIG_PATH, VOCAB_PATH)
        cls.tokenizer = CharacterTokenizer.load(VOCAB_PATH)
        cls.train_texts = load_training_texts(TRAIN_PATH)

    def _build_seeded_model(self, seed: int = 42) -> TinyLM:
        torch.manual_seed(seed)
        model = TinyLM(self.config)
        model.eval()
        return model

    def test_01_model_initialization(self) -> None:
        model = self._build_seeded_model(42)
        self.assertIsInstance(model, TinyLM)
        self.assertEqual(len(model.blocks), self.config.num_layers)
        self.assertIsNot(
            model.lm_head.weight,
            model.embeddings.token_embedding.weight,
            "Input token embeddings and lm_head weights must be untied.",
        )

    def test_02_correct_vocabulary_size(self) -> None:
        expected_vocab_size = load_vocab_size(VOCAB_PATH)
        self.assertEqual(self.config.vocab_size, expected_vocab_size)
        self.assertEqual(self.config.vocab_size, self.tokenizer.get_vocab_size())

        model = self._build_seeded_model(42)
        self.assertEqual(model.embeddings.token_embedding.num_embeddings, expected_vocab_size)
        self.assertEqual(model.lm_head.out_features, expected_vocab_size)

    def test_03_correct_parameter_count(self) -> None:
        model = self._build_seeded_model(42)
        breakdown = model.parameter_breakdown()
        total = model.count_parameters()
        self.assertEqual(total, breakdown["total"])
        self.assertEqual(
            total,
            breakdown["token_embeddings"]
            + breakdown["positional_embeddings"]
            + breakdown["attention"]
            + breakdown["feed_forward"]
            + breakdown["layer_norm"]
            + breakdown["output_projection"],
        )

        # Verify exact analytical formulas for baseline dimensions
        v = self.config.vocab_size
        d = self.config.hidden_dim
        ctx = self.config.context_length
        l = self.config.num_layers
        f = self.config.ffn_dim

        self.assertEqual(breakdown["token_embeddings"], v * d)
        self.assertEqual(breakdown["positional_embeddings"], ctx * d)
        self.assertEqual(breakdown["attention"], l * 4 * (d * d + d))
        self.assertEqual(breakdown["feed_forward"], l * ((d * f + f) + (f * d + d)))
        self.assertEqual(breakdown["layer_norm"], (2 * l + 1) * (2 * d))
        self.assertEqual(breakdown["output_projection"], d * v)

    def test_04_forward_pass_single_sequence(self) -> None:
        model = self._build_seeded_model(42)
        ids = self.tokenizer.encode(self.train_texts[0])[:64]
        x = torch.tensor([ids], dtype=torch.long)
        with torch.no_grad():
            logits = model(x)
        self.assertEqual(logits.shape, (1, 64, self.config.vocab_size))

    def test_05_forward_pass_batch(self) -> None:
        model = self._build_seeded_model(42)
        batch_ids = [self.tokenizer.encode(text)[:48] for text in self.train_texts[:4]]
        x = torch.tensor(batch_ids, dtype=torch.long)
        with torch.no_grad():
            logits = model(x)
        self.assertEqual(logits.shape, (4, 48, self.config.vocab_size))

    def test_06_output_tensor_shape_and_raw_logits(self) -> None:
        model = self._build_seeded_model(42)
        x = torch.randint(0, self.config.vocab_size, (2, 16), dtype=torch.long)
        with torch.no_grad():
            logits = model(x)
        self.assertEqual(logits.shape, (2, 16, self.config.vocab_size))
        self.assertEqual(logits.dtype, torch.float32)
        # Raw logits can be negative and do not sum to 1 along vocab dimension.
        row_sums = logits.sum(dim=-1)
        self.assertFalse(torch.allclose(row_sums, torch.ones_like(row_sums), atol=1e-3))

    def test_07_sequence_length_one(self) -> None:
        model = self._build_seeded_model(42)
        x = torch.randint(0, self.config.vocab_size, (3, 1), dtype=torch.long)
        with torch.no_grad():
            logits = model(x)
        self.assertEqual(logits.shape, (3, 1, self.config.vocab_size))

    def test_08_maximum_context_length_128(self) -> None:
        model = self._build_seeded_model(42)
        x = torch.randint(0, self.config.vocab_size, (2, self.config.context_length), dtype=torch.long)
        with torch.no_grad():
            logits = model(x)
        self.assertEqual(logits.shape, (2, 128, self.config.vocab_size))

    def test_09_reject_sequence_longer_than_128(self) -> None:
        model = self._build_seeded_model(42)
        x = torch.randint(0, self.config.vocab_size, (1, self.config.context_length + 1), dtype=torch.long)
        with self.assertRaises(ValueError):
            model(x)

    def test_10_invalid_token_id_and_shape_handling(self) -> None:
        model = self._build_seeded_model(42)
        with self.assertRaises(ValueError):
            model(torch.tensor([[-1, 4, 5]], dtype=torch.long))
        with self.assertRaises(ValueError):
            model(torch.tensor([[0, self.config.vocab_size]], dtype=torch.long))
        with self.assertRaises(TypeError):
            model(torch.tensor([[1.0, 2.0]], dtype=torch.float32))
        with self.assertRaises(ValueError):
            model(torch.tensor([1, 2, 3], dtype=torch.long))
        with self.assertRaises(ValueError):
            model(torch.empty((1, 0), dtype=torch.long))

    def test_11_invalid_configuration_handling(self) -> None:
        base = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

        # hidden_dim not divisible by num_heads
        bad_div = TinyLMConfig(
            vocab_size=self.config.vocab_size,
            num_layers=base["num_layers"],
            hidden_dim=130,
            num_heads=4,
            head_dim=32,
            context_length=base["context_length"],
            ffn_dim=base["ffn_dim"],
            dropout=base["dropout"],
        )
        with self.assertRaises(ValueError):
            TinyLM(bad_div)

        # head_dim mismatch with hidden_dim // num_heads
        bad_head = TinyLMConfig(
            vocab_size=self.config.vocab_size,
            num_layers=base["num_layers"],
            hidden_dim=128,
            num_heads=4,
            head_dim=64,
            context_length=base["context_length"],
            ffn_dim=base["ffn_dim"],
            dropout=base["dropout"],
        )
        with self.assertRaises(ValueError):
            TinyLM(bad_head)

        # Unsupported precision / device / dropout
        with self.assertRaises(ValueError):
            TinyLMConfig(
                vocab_size=self.config.vocab_size,
                num_layers=4,
                hidden_dim=128,
                num_heads=4,
                head_dim=32,
                context_length=128,
                ffn_dim=512,
                dropout=1.2,
            ).validate()

        with self.assertRaises(ValueError):
            TinyLMConfig(
                vocab_size=self.config.vocab_size,
                num_layers=4,
                hidden_dim=128,
                num_heads=4,
                head_dim=32,
                context_length=128,
                ffn_dim=512,
                dropout=0.1,
                device="CUDA",
            ).validate()

    def test_12_causal_masking_correctness(self) -> None:
        model = self._build_seeded_model(42)
        model.eval()

        seq_len = 24
        cutoff = 10
        x_orig = torch.randint(0, self.config.vocab_size, (2, seq_len), dtype=torch.long)
        x_mod = x_orig.clone()
        # Mutate all future positions >= cutoff while keeping prefix [0:cutoff] identical.
        x_mod[:, cutoff:] = (x_orig[:, cutoff:] + 17) % self.config.vocab_size

        with torch.no_grad():
            logits_orig = model(x_orig)
            logits_mod = model(x_mod)

        self.assertTrue(
            torch.allclose(logits_orig[:, :cutoff, :], logits_mod[:, :cutoff, :], atol=1e-6, rtol=0.0),
            "Prefix logits changed when future tokens were modified; causal mask leaked future info.",
        )
        self.assertFalse(
            torch.allclose(logits_orig[:, cutoff:, :], logits_mod[:, cutoff:, :], atol=1e-6),
            "Future logits should differ when future tokens change.",
        )

    def test_13_gradient_flow_without_weight_updates(self) -> None:
        torch.manual_seed(42)
        model = TinyLM(self.config)
        model.train()

        # Snapshot initial weights to prove no weight updates occur.
        initial_weight_snapshot = {k: v.detach().clone() for k, v in model.state_dict().items()}

        x = torch.randint(0, self.config.vocab_size, (2, 16), dtype=torch.long)
        logits = model(x)
        loss = logits.pow(2).mean()
        loss.backward()

        for name, param in model.named_parameters():
            self.assertIsNotNone(param.grad, f"Missing gradient for {name}")
            self.assertTrue(torch.isfinite(param.grad).all(), f"Non-finite gradient for {name}")
            self.assertGreater(param.grad.abs().sum().item(), 0.0, f"Zero gradient for {name}")

        model.zero_grad(set_to_none=True)
        for name, tensor in model.state_dict().items():
            self.assertTrue(torch.equal(tensor, initial_weight_snapshot[name]), f"Weights changed for {name}")

    def test_14_random_initialization_reproducibility_without_pretrained_weights(self) -> None:
        m1 = self._build_seeded_model(123)
        m2 = self._build_seeded_model(123)
        m3 = self._build_seeded_model(999)

        for (n1, p1), (n2, p2) in zip(m1.state_dict().items(), m2.state_dict().items()):
            self.assertEqual(n1, n2)
            self.assertTrue(torch.equal(p1, p2), f"Same seed differed at {n1}")

        diffs = [
            not torch.equal(p1, p3)
            for p1, p3 in zip(m1.parameters(), m3.parameters())
        ]
        self.assertTrue(any(diffs), "Different random seeds produced identical parameters.")

    def test_15_cpu_execution_and_fp32(self) -> None:
        model = self._build_seeded_model(42)
        for name, param in model.named_parameters():
            self.assertEqual(param.device.type, "cpu", f"Parameter {name} not on CPU")
            self.assertEqual(param.dtype, torch.float32, f"Parameter {name} not FP32")

        x = torch.randint(0, self.config.vocab_size, (2, 12), dtype=torch.long, device="cpu")
        with torch.no_grad():
            logits = model(x)
        self.assertEqual(logits.device.type, "cpu")
        self.assertEqual(logits.dtype, torch.float32)


if __name__ == "__main__":
    unittest.main(verbosity=2)
