"""Unit and integration tests for Phase 12 BPE-512 model integration & padding safety."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

import torch
import torch.nn as nn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from model.padded_attention import forward_with_padding_mask  # noqa: E402
from model.tinylm import TinyLM, TinyLMConfig  # noqa: E402
from tokenizer.bpe_tokenizer import BPETokenizer  # noqa: E402
from training.bpe_dataset import PaddedNextTokenDataset  # noqa: E402
from training.bpe_trainer import BPETrainer, build_bpe_trainer  # noqa: E402
from training.checkpoint import load_checkpoint  # noqa: E402
from training.config import TrainingConfig  # noqa: E402


BPE_MODEL_CFG = PROJECT_ROOT / "configs" / "bpe_512.json"
BPE_TRAIN_CFG = PROJECT_ROOT / "configs" / "training_bpe_512.json"
BPE_VOCAB = PROJECT_ROOT / "tokenizer" / "bpe_vocab.json"
EXP_TRAIN = PROJECT_ROOT / "data" / "expanded" / "processed" / "train.jsonl"
EXP_VAL = PROJECT_ROOT / "data" / "expanded" / "processed" / "validation.jsonl"


class TestBPEIntegration(unittest.TestCase):
    """Covers all 18 Phase 12 BPE-512 integration, padding, and safety tests."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tokenizer = BPETokenizer.load(BPE_VOCAB)
        cls.model_config = TinyLMConfig.from_json(BPE_MODEL_CFG, vocab_size=cls.tokenizer.get_vocab_size())
        cls.train_cfg = TrainingConfig.from_json(BPE_TRAIN_CFG)
        cls.train_ds = PaddedNextTokenDataset(EXP_TRAIN, cls.tokenizer, cls.model_config.context_length)
        cls.val_ds = PaddedNextTokenDataset(EXP_VAL, cls.tokenizer, cls.model_config.context_length)

    def test_01_bpe_model_initialization(self) -> None:
        torch.manual_seed(42)
        model = TinyLM(self.model_config).to("cpu")
        self.assertEqual(len(model.blocks), 4)
        self.assertEqual(model.config.tokenizer_type, "bpe")

    def test_02_vocabulary_size(self) -> None:
        self.assertEqual(self.tokenizer.get_vocab_size(), 512)
        self.assertEqual(self.model_config.vocab_size, 512)
        model = TinyLM(self.model_config)
        self.assertEqual(model.embeddings.token_embedding.num_embeddings, 512)
        self.assertEqual(model.lm_head.out_features, 512)

    def test_03_parameter_count(self) -> None:
        model = TinyLM(self.model_config)
        breakdown = model.parameter_breakdown()
        self.assertEqual(model.count_parameters(), 940800)
        self.assertEqual(breakdown["token_embeddings"], 512 * 128)
        self.assertEqual(breakdown["output_projection"], 512 * 128)
        self.assertEqual(breakdown["total"], 940800)

    def test_04_bpe_input_encoding(self) -> None:
        text = "Once upon a time, Tim smiled."
        ids = self.tokenizer.encode(text, add_eos=True)
        self.assertEqual(ids[-1], self.tokenizer.eos_id)
        self.assertTrue(all(0 <= i < 512 for i in ids))

    def test_05_short_story_padding(self) -> None:
        # All 1,500 validation stories (including 7 < 129 tokens) must be preserved.
        self.assertEqual(self.val_ds.story_count, 1500)
        self.assertEqual(self.val_ds.padded_short_stories, 7)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "short.jsonl"
            path.write_text(
                json.dumps({"id": "s1", "text": "Once upon a time."}) + "\n"
                + json.dumps({"id": "s2", "text": "Once upon a time, a little cat played in the sun."}) + "\n",
                encoding="utf-8",
            )
            ds = PaddedNextTokenDataset(path, self.tokenizer, context_length=128)
            self.assertEqual(ds.story_count, 2)
            self.assertEqual(ds.padded_short_stories, 2)
            x, y, mask = ds.collate_windows([0, 1])
            self.assertEqual(x.shape, y.shape)
            self.assertEqual(x.shape, mask.shape)
            self.assertIn(self.tokenizer.pad_id, x[0].tolist())
            self.assertEqual(mask[0].sum().item(), len(ds.get_raw_window(0)[0]))

    def test_06_mixed_length_batches(self) -> None:
        # Find one short-story window and one full 128-token window in val_ds.
        short_win_idx = next(
            i for i in range(len(self.val_ds)) if len(self.val_ds.get_raw_window(i)[0]) < 128
        )
        long_win_idx = next(
            i for i in range(len(self.val_ds)) if len(self.val_ds.get_raw_window(i)[0]) == 128
        )
        x, y, mask = self.val_ds.collate_windows([short_win_idx, long_win_idx])
        self.assertEqual(x.shape, (2, 128))
        self.assertEqual(y.shape, (2, 128))
        self.assertEqual(mask.shape, (2, 128))
        self.assertLess(int(mask[0].sum().item()), 128)
        self.assertEqual(int(mask[1].sum().item()), 128)

    def test_07_input_target_shifting(self) -> None:
        short_idx = next(
            i for i in range(len(self.val_ds)) if len(self.val_ds.get_raw_window(i)[0]) < 128
        )
        x_row, y_row = self.val_ds.get_raw_window(short_idx)
        self.assertEqual(x_row[1:], y_row[:-1])

    def test_08_ignored_padding_targets(self) -> None:
        torch.manual_seed(42)
        model = TinyLM(self.model_config).to("cpu")
        model.eval()
        criterion = nn.CrossEntropyLoss(ignore_index=self.tokenizer.pad_id)

        x_raw, y_raw = self.val_ds.get_raw_window(
            next(i for i in range(len(self.val_ds)) if len(self.val_ds.get_raw_window(i)[0]) < 128)
        )
        valid_len = len(x_raw)
        x_unpadded = torch.tensor([x_raw], dtype=torch.long)
        y_unpadded = torch.tensor([y_raw], dtype=torch.long)
        m_unpadded = torch.ones_like(x_unpadded)

        pad_len = 128 - valid_len
        x_padded = torch.tensor([x_raw + [self.tokenizer.pad_id] * pad_len], dtype=torch.long)
        y_padded = torch.tensor([y_raw + [self.tokenizer.pad_id] * pad_len], dtype=torch.long)
        m_padded = torch.tensor([[1] * valid_len + [0] * pad_len], dtype=torch.long)

        with torch.no_grad():
            loss_unpadded = criterion(
                forward_with_padding_mask(model, x_unpadded, m_unpadded).view(-1, 512),
                y_unpadded.view(-1),
            )
            loss_padded = criterion(
                forward_with_padding_mask(model, x_padded, m_padded).view(-1, 512),
                y_padded.view(-1),
            )
        self.assertAlmostEqual(float(loss_unpadded.item()), float(loss_padded.item()), places=5)

    def test_09_eos_handling_no_pad_to_real_targets(self) -> None:
        short_idx = next(
            i for i in range(len(self.val_ds)) if len(self.val_ds.get_raw_window(i)[0]) < 128
        )
        x, y, mask = self.val_ds.collate_windows([short_idx])
        valid_len = int(mask[0].sum().item())
        self.assertEqual(int(y[0, valid_len - 1].item()), self.tokenizer.eos_id)
        # All positions >= valid_len must have PAD in both x and y (no PAD -> real target).
        self.assertTrue((x[0, valid_len:] == self.tokenizer.pad_id).all().item())
        self.assertTrue((y[0, valid_len:] == self.tokenizer.pad_id).all().item())

    def test_10_story_boundary_safety(self) -> None:
        story_a = "A" * 60
        story_b = "Z" * 60
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "two.jsonl"
            path.write_text(
                json.dumps({"id": "a", "text": story_a}) + "\n"
                + json.dumps({"id": "b", "text": story_b}) + "\n",
                encoding="utf-8",
            )
            ds = PaddedNextTokenDataset(path, self.tokenizer, context_length=32)
            for idx in range(len(ds)):
                x_row, y_row = ds.get_raw_window(idx)
                self.assertNotIn(self.tokenizer.eos_id, x_row)
                x_text = self.tokenizer.decode(x_row)
                y_text = self.tokenizer.decode(y_row, skip_special_tokens=True)
                self.assertFalse("A" in x_text and "Z" in x_text)
                self.assertFalse("A" in y_text and "Z" in y_text)

    def test_11_causal_attention_masking(self) -> None:
        torch.manual_seed(42)
        model = TinyLM(self.model_config).to("cpu")
        model.eval()

        x = torch.randint(4, 512, (2, 24), dtype=torch.long)
        mask_all_ones = torch.ones_like(x)
        with torch.no_grad():
            direct_logits = model(x)
            masked_logits = forward_with_padding_mask(model, x, mask_all_ones)
        self.assertTrue(torch.allclose(direct_logits, masked_logits, atol=1e-6))

        x_mod = x.clone()
        x_mod[:, 10:] = (x[:, 10:] + 13) % 500 + 4
        with torch.no_grad():
            out_a = forward_with_padding_mask(model, x, mask_all_ones)
            out_b = forward_with_padding_mask(model, x_mod, mask_all_ones)
        self.assertTrue(torch.allclose(out_a[:, :10, :], out_b[:, :10, :], atol=1e-6, rtol=0.0))

    def test_12_padding_attention_masking_and_nan_prevention(self) -> None:
        torch.manual_seed(42)
        model = TinyLM(self.model_config).to("cpu")
        model.eval()

        # Left-padded prefix test proves valid later tokens cannot attend to masked PAD prefix.
        x_a = torch.tensor([[0, 0, 0, 15, 22, 37, 41, 55]], dtype=torch.long)
        x_b = torch.tensor([[99, 120, 250, 15, 22, 37, 41, 55]], dtype=torch.long)
        mask = torch.tensor([[0, 0, 0, 1, 1, 1, 1, 1]], dtype=torch.long)

        with torch.no_grad():
            out_a = forward_with_padding_mask(model, x_a, mask)
            out_b = forward_with_padding_mask(model, x_b, mask)

        self.assertTrue(torch.isfinite(out_a).all().item())
        self.assertTrue(torch.isfinite(out_b).all().item())
        self.assertTrue(torch.allclose(out_a[:, 3:, :], out_b[:, 3:, :], atol=1e-6, rtol=0.0))

        # All-zero mask must also never produce NaN.
        zero_mask = torch.zeros_like(x_a)
        with torch.no_grad():
            out_zero = forward_with_padding_mask(model, x_a, zero_mask)
        self.assertTrue(torch.isfinite(out_zero).all().item())

    def _make_trainer(self, tmp_path: Path, seed: int = 42, max_steps: int = 3, eval_interval: int = 3) -> BPETrainer:
        torch.manual_seed(seed)
        model = TinyLM(self.model_config).to("cpu")
        cfg = TrainingConfig(
            batch_size=4,
            max_steps=max_steps,
            eval_interval=eval_interval,
            eval_batches=1,
            log_interval=1,
            seed=seed,
            train_path=str(EXP_TRAIN),
            val_path=str(EXP_VAL),
            model_config_path=str(BPE_MODEL_CFG),
            vocab_path=str(BPE_VOCAB),
        )
        return BPETrainer(
            model=model,
            train_dataset=self.train_ds,
            val_dataset=self.val_ds,
            training_config=cfg,
            checkpoint_dir=tmp_path / "ckpt",
            log_path=tmp_path / "log.jsonl",
        )

    def test_13_gradient_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp), max_steps=2, eval_interval=2)
            x, y, mask = trainer.train_dataset.sample_batch(4, trainer.rng)
            trainer.optimizer.zero_grad(set_to_none=True)
            logits = forward_with_padding_mask(trainer.model, x, mask)
            loss = trainer.criterion(logits.view(-1, logits.size(-1)), y.view(-1))
            loss.backward()
            for name, p in trainer.model.named_parameters():
                self.assertIsNotNone(p.grad, f"Missing grad for {name}")
                self.assertTrue(torch.isfinite(p.grad).all(), f"Non-finite grad for {name}")

    def test_14_optimizer_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp), max_steps=2, eval_interval=2)
            before = {k: v.detach().clone() for k, v in trainer.model.state_dict().items()}
            loss, grad_norm = trainer.train_step()
            self.assertTrue(torch.isfinite(torch.tensor(loss)))
            self.assertTrue(torch.isfinite(torch.tensor(grad_norm)))
            self.assertTrue(any(not torch.equal(before[k], v) for k, v in trainer.model.state_dict().items()))

    def test_15_validation_loss_masking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp), max_steps=2, eval_interval=2)
            before = {k: v.detach().clone() for k, v in trainer.model.state_dict().items()}
            val_loss = trainer.evaluate(num_batches=2)
            self.assertTrue(torch.isfinite(torch.tensor(val_loss)))
            for p in trainer.model.parameters():
                self.assertIsNone(p.grad)
            for k, v in trainer.model.state_dict().items():
                self.assertTrue(torch.equal(before[k], v))

    def test_16_checkpoint_save_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trainer = self._make_trainer(tmp_path, max_steps=2, eval_interval=2)
            trainer.train(max_steps=2)

            reloaded_model = TinyLM(self.model_config).to("cpu")
            payload = load_checkpoint(tmp_path / "ckpt" / "best.pt", reloaded_model)
            self.assertEqual(payload["vocab_size"], 512)
            self.assertEqual(payload["step"], 2)
            for k, v in trainer.model.state_dict().items():
                self.assertTrue(torch.equal(v, reloaded_model.state_dict()[k]))

    def test_17_cpu_execution(self) -> None:
        model = TinyLM(self.model_config).to("cpu")
        x, y, mask = self.val_ds.collate_windows([0, 1])
        self.assertEqual(x.device.type, "cpu")
        self.assertEqual(y.device.type, "cpu")
        self.assertEqual(mask.device.type, "cpu")
        out = forward_with_padding_mask(model, x, mask)
        self.assertEqual(out.device.type, "cpu")
        self.assertEqual(out.dtype, torch.float32)

    def test_18_reproducibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            t1 = self._make_trainer(tmp_path / "r1", seed=42, max_steps=3, eval_interval=3)
            s1 = t1.train(max_steps=3)

            t2 = self._make_trainer(tmp_path / "r2", seed=42, max_steps=3, eval_interval=3)
            s2 = t2.train(max_steps=3)

            self.assertAlmostEqual(s1["last_train_loss"], s2["last_train_loss"], places=6)
            self.assertAlmostEqual(s1["last_val_loss"], s2["last_val_loss"], places=6)
            for k, v in t1.model.state_dict().items():
                self.assertTrue(torch.equal(v, t2.model.state_dict()[k]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
