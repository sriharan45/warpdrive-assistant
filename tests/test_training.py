"""Unit and integration tests for the TinyLM training pipeline (Phase 6)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

import torch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from model.tinylm import TinyLM, TinyLMConfig  # noqa: E402
from tokenizer.char_tokenizer import CharacterTokenizer  # noqa: E402
from training.checkpoint import REQUIRED_CHECKPOINT_KEYS, load_checkpoint, save_checkpoint  # noqa: E402
from training.config import TrainingConfig  # noqa: E402
from training.dataset import NextTokenDataset  # noqa: E402
from training.trainer import Trainer  # noqa: E402


MODEL_CONFIG_PATH = PROJECT_ROOT / "configs" / "baseline.json"
TRAINING_CONFIG_PATH = PROJECT_ROOT / "configs" / "training.json"
VOCAB_PATH = PROJECT_ROOT / "tokenizer" / "char_vocab.json"
TRAIN_PATH = PROJECT_ROOT / "data" / "processed" / "train.jsonl"
VAL_PATH = PROJECT_ROOT / "data" / "processed" / "validation.jsonl"


class TestTrainingPipeline(unittest.TestCase):
    """Comprehensive CPU-only test suite for Phase 6 training infrastructure."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.model_config = TinyLMConfig.from_project_files(MODEL_CONFIG_PATH, VOCAB_PATH)
        cls.tokenizer = CharacterTokenizer.load(VOCAB_PATH)
        cls.train_dataset = NextTokenDataset(TRAIN_PATH, cls.tokenizer, cls.model_config.context_length)
        cls.val_dataset = NextTokenDataset(VAL_PATH, cls.tokenizer, cls.model_config.context_length)

    def _make_trainer(
        self,
        tmpdir: Path,
        seed: int = 42,
        batch_size: int = 4,
        max_steps: int = 4,
        eval_interval: int = 2,
    ) -> Trainer:
        torch.manual_seed(seed)
        model = TinyLM(self.model_config).to("cpu")
        cfg = TrainingConfig(
            batch_size=batch_size,
            max_steps=max_steps,
            learning_rate=3e-4,
            weight_decay=0.01,
            eval_interval=eval_interval,
            eval_batches=2,
            log_interval=1,
            gradient_clip=1.0,
            seed=seed,
            device="cpu",
            checkpoint_dir=str(tmpdir / "checkpoints"),
            early_stopping_patience=5,
            log_dir=str(tmpdir / "logs"),
        )
        return Trainer(
            model=model,
            train_dataset=self.train_dataset,
            val_dataset=self.val_dataset,
            training_config=cfg,
        )

    def test_01_dataset_loading(self) -> None:
        self.assertEqual(self.train_dataset.story_count, 4500)
        self.assertEqual(self.val_dataset.story_count, 500)
        self.assertGreater(len(self.train_dataset), 0)
        self.assertGreater(len(self.val_dataset), 0)

    def test_02_correct_input_target_shifting(self) -> None:
        gen = torch.Generator(device="cpu").manual_seed(42)
        x, y = self.train_dataset.sample_batch(batch_size=4, generator=gen)
        # Target at t equals input at t + 1 for every position 0..T-2.
        self.assertTrue(torch.equal(x[:, 1:], y[:, :-1]))

    def test_03_input_target_shape_compatibility(self) -> None:
        gen = torch.Generator(device="cpu").manual_seed(42)
        x, y = self.train_dataset.sample_batch(batch_size=6, generator=gen)
        self.assertEqual(x.shape, (6, self.model_config.context_length))
        self.assertEqual(y.shape, (6, self.model_config.context_length))
        self.assertEqual(x.dtype, torch.long)
        self.assertEqual(y.dtype, torch.long)

    def test_04_context_length_enforcement(self) -> None:
        with self.assertRaises(ValueError):
            NextTokenDataset(VAL_PATH, self.tokenizer, context_length=0)

        with tempfile.TemporaryDirectory() as tmp:
            tiny_file = Path(tmp) / "tiny.jsonl"
            tiny_file.write_text(json.dumps({"id": "t1", "text": "Short."}) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                NextTokenDataset(tiny_file, self.tokenizer, context_length=self.model_config.context_length)

    def test_05_batch_generation(self) -> None:
        gen_a = torch.Generator(device="cpu").manual_seed(99)
        gen_b = torch.Generator(device="cpu").manual_seed(99)
        xa, ya = self.train_dataset.sample_batch(batch_size=5, generator=gen_a)
        xb, yb = self.train_dataset.sample_batch(batch_size=5, generator=gen_b)
        self.assertTrue(torch.equal(xa, xb))
        self.assertTrue(torch.equal(ya, yb))

    def test_06_valid_token_ids(self) -> None:
        gen = torch.Generator(device="cpu").manual_seed(7)
        x, y = self.train_dataset.sample_batch(batch_size=8, generator=gen)
        vocab_size = self.tokenizer.get_vocab_size()
        self.assertGreaterEqual(int(x.min().item()), 0)
        self.assertLess(int(x.max().item()), vocab_size)
        self.assertGreaterEqual(int(y.min().item()), 0)
        self.assertLess(int(y.max().item()), vocab_size)

    def test_07_train_validation_separation(self) -> None:
        self.assertNotEqual(
            self.train_dataset.source_path.resolve(),
            self.val_dataset.source_path.resolve(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            torch.manual_seed(42)
            model = TinyLM(self.model_config)
            cfg = TrainingConfig(checkpoint_dir=str(Path(tmp) / "ckpt"), log_dir=str(Path(tmp) / "log"))
            with self.assertRaises(ValueError):
                Trainer(
                    model=model,
                    train_dataset=self.train_dataset,
                    val_dataset=self.train_dataset,
                    training_config=cfg,
                )

    def test_08_configuration_loading(self) -> None:
        cfg = TrainingConfig.from_json(TRAINING_CONFIG_PATH)
        self.assertEqual(cfg.batch_size, 8)
        self.assertEqual(cfg.max_steps, 1000)
        self.assertAlmostEqual(cfg.learning_rate, 0.0003)
        self.assertEqual(cfg.seed, 42)
        self.assertEqual(cfg.device, "cpu")

    def test_09_invalid_configuration_handling(self) -> None:
        with self.assertRaises(ValueError):
            TrainingConfig(batch_size=0).validate()
        with self.assertRaises(ValueError):
            TrainingConfig(learning_rate=-1e-4).validate()
        with self.assertRaises(ValueError):
            TrainingConfig(device="cuda").validate()
        with self.assertRaises(ValueError):
            TrainingConfig(gradient_clip=0.0).validate()
        with self.assertRaises(ValueError):
            TrainingConfig(early_stopping_patience=-1).validate()

        with tempfile.TemporaryDirectory() as tmp:
            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text(json.dumps({"batch_size": 8, "unknown_key": 123}), encoding="utf-8")
            with self.assertRaises(ValueError):
                TrainingConfig.from_json(bad_json)

    def test_10_training_loss_calculation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp))
            loss, grad_norm = trainer.train_step()
            self.assertTrue(torch.isfinite(torch.tensor(loss)))
            self.assertGreater(loss, 0.0)
            self.assertTrue(torch.isfinite(torch.tensor(grad_norm)))

    def test_11_gradient_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp))
            trainer.model.train()
            x, y = trainer.train_dataset.sample_batch(4, trainer.rng)
            trainer.optimizer.zero_grad(set_to_none=True)
            logits = trainer.model(x)
            loss = trainer.criterion(logits.view(-1, logits.size(-1)), y.view(-1))
            loss.backward()
            for name, param in trainer.model.named_parameters():
                self.assertIsNotNone(param.grad, f"Missing gradient for {name}")
                self.assertTrue(torch.isfinite(param.grad).all(), f"Non-finite gradient for {name}")

    def test_12_optimizer_weight_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp))
            before = {k: v.detach().clone() for k, v in trainer.model.state_dict().items()}
            trainer.train_step()
            changed = [
                not torch.equal(before[k], v)
                for k, v in trainer.model.state_dict().items()
            ]
            self.assertTrue(any(changed), "Weights did not change after train_step().")

    def test_13_validation_without_gradients(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp))
            trainer.optimizer.zero_grad(set_to_none=True)
            before = {k: v.detach().clone() for k, v in trainer.model.state_dict().items()}
            val_loss = trainer.evaluate(num_batches=2)
            self.assertTrue(torch.isfinite(torch.tensor(val_loss)))
            for name, param in trainer.model.named_parameters():
                self.assertIsNone(param.grad, f"Gradient computed during validation for {name}")
            for k, v in trainer.model.state_dict().items():
                self.assertTrue(torch.equal(before[k], v), f"Weights changed during validation at {k}")

    def test_14_checkpoint_saving_and_best_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trainer = self._make_trainer(tmp_path, max_steps=2, eval_interval=2)
            trainer.train(max_steps=2)

            best_path = tmp_path / "checkpoints" / "best.pt"
            latest_path = tmp_path / "checkpoints" / "latest.pt"
            self.assertTrue(best_path.is_file())
            self.assertTrue(latest_path.is_file())

            payload = torch.load(best_path, map_location="cpu", weights_only=True)
            self.assertTrue(REQUIRED_CHECKPOINT_KEYS.issubset(set(payload.keys())))

            # Force best_val_loss artificially low to confirm worse val_loss never overwrites best.pt.
            best_bytes_before = best_path.read_bytes()
            trainer.best_val_loss = 0.0001
            trainer.train(max_steps=4)
            self.assertEqual(best_path.read_bytes(), best_bytes_before)

    def test_15_checkpoint_loading_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trainer_a = self._make_trainer(tmp_path, max_steps=2, eval_interval=2)
            trainer_a.train(max_steps=2)

            ckpt_path = tmp_path / "checkpoints" / "latest.pt"
            trainer_b = self._make_trainer(tmp_path / "other", seed=999)
            loaded = load_checkpoint(ckpt_path, trainer_b.model, trainer_b.optimizer)

            self.assertEqual(loaded["step"], 2)
            self.assertEqual(loaded["vocab_size"], self.model_config.vocab_size)
            for k, v in trainer_a.model.state_dict().items():
                self.assertTrue(torch.equal(v, trainer_b.model.state_dict()[k]))

            # Reject mismatched vocab_size checkpoint
            bad_ckpt = tmp_path / "bad.pt"
            bad_payload = dict(loaded)
            bad_payload["vocab_size"] = self.model_config.vocab_size + 1
            torch.save(bad_payload, bad_ckpt)
            with self.assertRaises(ValueError):
                load_checkpoint(bad_ckpt, trainer_b.model)

    def test_16_resume_step_correctness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trainer_1 = self._make_trainer(tmp_path, max_steps=2, eval_interval=2)
            summary_1 = trainer_1.train(max_steps=2)
            self.assertEqual(summary_1["final_step"], 2)

            trainer_2 = self._make_trainer(tmp_path, max_steps=5, eval_interval=2)
            summary_2 = trainer_2.train(max_steps=5, resume_from=tmp_path / "checkpoints" / "latest.pt")
            self.assertEqual(summary_2["final_step"], 5)
            self.assertEqual(trainer_2.current_step, 5)
            # Only steps 3, 4, 5 executed after resuming from step 2.
            self.assertEqual([entry["step"] for entry in trainer_2.history], [3, 4, 5])

    def test_17_cpu_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trainer = self._make_trainer(Path(tmp))
            x, y = trainer.train_dataset.sample_batch(4, trainer.rng)
            self.assertEqual(x.device.type, "cpu")
            self.assertEqual(y.device.type, "cpu")
            for param in trainer.model.parameters():
                self.assertEqual(param.device.type, "cpu")
                self.assertEqual(param.dtype, torch.float32)

    def test_18_reproducibility_with_fixed_seed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            t1 = self._make_trainer(tmp_path / "run1", seed=42, max_steps=3, eval_interval=3)
            s1 = t1.train(max_steps=3)

            t2 = self._make_trainer(tmp_path / "run2", seed=42, max_steps=3, eval_interval=3)
            s2 = t2.train(max_steps=3)

            self.assertAlmostEqual(s1["last_train_loss"], s2["last_train_loss"], places=6)
            self.assertAlmostEqual(s1["last_val_loss"], s2["last_val_loss"], places=6)
            for k, v in t1.model.state_dict().items():
                self.assertTrue(torch.equal(v, t2.model.state_dict()[k]))

    def test_19_expanded_config_and_path_selection(self) -> None:
        exp_cfg_path = PROJECT_ROOT / "configs" / "training_expanded.json"
        cfg = TrainingConfig.from_json(exp_cfg_path)
        self.assertEqual(cfg.max_steps, 3000)
        self.assertEqual(cfg.train_path, "data/expanded/processed/train.jsonl")
        self.assertEqual(cfg.val_path, "data/expanded/processed/validation.jsonl")
        self.assertEqual(cfg.checkpoint_dir, "checkpoints/expanded")
        self.assertNotEqual(cfg.checkpoint_dir, "checkpoints")

    def test_20_checkpoint_directory_separation(self) -> None:
        from training.train import build_trainer

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = TrainingConfig(
                batch_size=4,
                max_steps=2,
                eval_interval=2,
                eval_batches=1,
                log_interval=1,
                train_path=str(PROJECT_ROOT / "data/expanded/processed/train.jsonl"),
                val_path=str(PROJECT_ROOT / "data/expanded/processed/validation.jsonl"),
                model_config_path=str(MODEL_CONFIG_PATH),
                vocab_path=str(VOCAB_PATH),
            )
            trainer = build_trainer(
                training_config=cfg,
                checkpoint_dir=tmp_path / "expanded_ckpt",
                log_path=tmp_path / "expanded_log.jsonl",
            )
            trainer.train(max_steps=2)
            self.assertTrue((tmp_path / "expanded_ckpt" / "best.pt").is_file())
            self.assertTrue((tmp_path / "expanded_ckpt" / "latest.pt").is_file())
            self.assertTrue((tmp_path / "expanded_log.jsonl").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
