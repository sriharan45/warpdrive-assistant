"""Comprehensive test suite for TinyLM Phase 15 reusable inference engine."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import torch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from generation import (  # noqa: E402
    DEFAULT_CHECKPOINT_PATH,
    DEFAULT_VOCAB_PATH,
    GenerationConfig,
    GenerationResult,
    TinyLMGenerator,
    TinyLMInference,
    load_inference_artifacts,
)
from generation.generate import build_arg_parser, main as cli_main  # noqa: E402
from generation.loader import load_tokenizer  # noqa: E402


BPE_CKPT = PROJECT_ROOT / "checkpoints" / "bpe_512" / "best.pt"
BPE_VOCAB = PROJECT_ROOT / "tokenizer" / "bpe_vocab.json"
BPE_MERGES = PROJECT_ROOT / "tokenizer" / "bpe_merges.txt"

CHAR_BASELINE_CKPT = PROJECT_ROOT / "checkpoints" / "best.pt"
CHAR_EXPANDED_CKPT = PROJECT_ROOT / "checkpoints" / "expanded" / "best.pt"
CHAR_VOCAB = PROJECT_ROOT / "tokenizer" / "char_vocab.json"


class TestTinyLMInferenceEngine(unittest.TestCase):
    """End-to-end verification suite for BPE-512 default inference and Char-94 compatibility."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = TinyLMInference(
            checkpoint_path=BPE_CKPT,
            vocab_path=BPE_VOCAB,
            merges_path=BPE_MERGES,
        ).load()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.engine.unload()

    def test_01_default_bpe_512_artifact_loading(self) -> None:
        default_engine = TinyLMInference()
        self.assertEqual(default_engine.checkpoint_path, DEFAULT_CHECKPOINT_PATH)
        self.assertEqual(default_engine.vocab_path, DEFAULT_VOCAB_PATH)

        st = self.engine.status()
        self.assertTrue(st["loaded"])
        self.assertEqual(st["tokenizer_type"], "bpe")
        self.assertEqual(st["vocab_size"], 512)
        self.assertEqual(st["context_length"], 128)
        self.assertEqual(st["parameter_count"], 940_800)
        self.assertEqual(st["checkpoint_step"], 3000)
        self.assertEqual(st["device"], "cpu")

        # Loader and engine modules must remain decoupled from the training package.
        loader_src = (PROJECT_ROOT / "generation" / "loader.py").read_text(encoding="utf-8")
        engine_src = (PROJECT_ROOT / "generation" / "engine.py").read_text(encoding="utf-8")
        self.assertNotIn("import training", loader_src)
        self.assertNotIn("from training", loader_src)
        self.assertNotIn("import training", engine_src)
        self.assertNotIn("from training", engine_src)

    def test_02_character_checkpoint_and_tokenizer_compatibility(self) -> None:
        for ckpt, expected_step in ((CHAR_BASELINE_CKPT, 1000), (CHAR_EXPANDED_CKPT, 3000)):
            with TinyLMInference(checkpoint_path=ckpt, vocab_path=CHAR_VOCAB) as char_engine:
                st = char_engine.status()
                self.assertTrue(st["loaded"])
                self.assertEqual(st["tokenizer_type"], "character")
                self.assertEqual(st["vocab_size"], 94)
                self.assertEqual(st["checkpoint_step"], expected_step)

                res = char_engine.generate("Once upon a time", max_new_tokens=15, greedy=True)
                self.assertEqual(res.tokenizer_type, "character")
                self.assertEqual(res.checkpoint_step, expected_step)
                self.assertTrue(res.full_text.startswith("Once upon a time"))
                self.assertGreater(res.num_generated_tokens, 0)

    def test_03_invalid_checkpoint_tokenizer_combinations(self) -> None:
        # BPE checkpoint + character vocab -> ValueError
        with self.assertRaises(ValueError):
            TinyLMInference(checkpoint_path=BPE_CKPT, vocab_path=CHAR_VOCAB).load()

        # Character checkpoint + BPE vocab -> ValueError
        with self.assertRaises(ValueError):
            TinyLMInference(checkpoint_path=CHAR_EXPANDED_CKPT, vocab_path=BPE_VOCAB).load()

        # Requested tokenizer_type mismatch against vocab metadata -> ValueError
        with self.assertRaises(ValueError):
            TinyLMInference(
                checkpoint_path=BPE_CKPT,
                vocab_path=BPE_VOCAB,
                tokenizer_type="character",
            ).load()

        # Passing merges_path to character tokenizer -> ValueError
        with self.assertRaises(ValueError):
            load_tokenizer(vocab_path=CHAR_VOCAB, merges_path=BPE_MERGES, tokenizer_type="character")

        # Swapped special-token IDs in vocab JSON -> ValueError
        with tempfile.TemporaryDirectory() as tmp:
            bad_vocab = Path(tmp) / "bad_special_vocab.json"
            payload = json.loads(BPE_VOCAB.read_text(encoding="utf-8"))
            payload["token_to_id"]["<PAD>"], payload["token_to_id"]["<UNK>"] = (
                payload["token_to_id"]["<UNK>"],
                payload["token_to_id"]["<PAD>"],
            )
            bad_vocab.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError):
                TinyLMInference(
                    checkpoint_path=BPE_CKPT,
                    vocab_path=bad_vocab,
                    merges_path=BPE_MERGES,
                ).load()

    def test_04_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_ckpt = Path(tmp) / "missing.pt"
            missing_vocab = Path(tmp) / "missing_vocab.json"
            missing_merges = Path(tmp) / "missing_merges.txt"

            with self.assertRaises(FileNotFoundError):
                TinyLMInference(checkpoint_path=missing_ckpt, vocab_path=BPE_VOCAB).load()

            with self.assertRaises(FileNotFoundError):
                TinyLMInference(checkpoint_path=BPE_CKPT, vocab_path=missing_vocab).load()

            with self.assertRaises(FileNotFoundError):
                TinyLMInference(
                    checkpoint_path=BPE_CKPT,
                    vocab_path=BPE_VOCAB,
                    merges_path=missing_merges,
                ).load()

    def test_05_load_and_unload_lifecycle(self) -> None:
        engine = TinyLMInference(checkpoint_path=BPE_CKPT, vocab_path=BPE_VOCAB)
        self.assertFalse(engine.is_loaded)
        self.assertFalse(engine.status()["loaded"])
        self.assertIsNone(engine.status()["vocab_size"])

        # Calling unload when already unloaded is safe and returns False.
        self.assertFalse(engine.unload())

        # Load once; repeated load() returns same engine without reloading.
        returned = engine.load()
        self.assertIs(returned, engine)
        self.assertTrue(engine.is_loaded)
        model_ref = engine._model
        self.assertIs(engine.load()._model, model_ref)

        # Populate encode cache via generation, then unload and confirm cleanup.
        _ = engine.generate("Once upon a time", max_new_tokens=5, greedy=True)
        self.assertGreater(engine.status()["encode_cache_size"] or 0, 0)
        self.assertTrue(engine.unload())
        self.assertFalse(engine.is_loaded)
        self.assertFalse(engine.unload())

        # Reload after unload works cleanly.
        engine.load()
        self.assertTrue(engine.is_loaded)
        engine.unload()

    def test_06_context_manager_cleanup(self) -> None:
        engine = TinyLMInference(checkpoint_path=BPE_CKPT, vocab_path=BPE_VOCAB)
        with engine as active:
            self.assertIs(active, engine)
            self.assertTrue(engine.is_loaded)
            res = active.generate("Once upon a time", max_new_tokens=8, greedy=True)
            self.assertGreater(res.num_generated_tokens, 0)
        self.assertFalse(engine.is_loaded)

        # Even if an exception occurs inside the block, __exit__ unloads cleanly.
        with self.assertRaises(RuntimeError):
            with engine as active:
                self.assertTrue(active.is_loaded)
                raise RuntimeError("Simulated failure inside context")
        self.assertFalse(engine.is_loaded)

    def test_07_generation_before_loading_and_after_unloading(self) -> None:
        engine = TinyLMInference(checkpoint_path=BPE_CKPT, vocab_path=BPE_VOCAB)
        with self.assertRaises(RuntimeError):
            engine.generate("Once upon a time", max_new_tokens=5)

        engine.load()
        res = engine.generate("Once upon a time", max_new_tokens=5, greedy=True)
        self.assertGreater(res.num_generated_tokens, 0)

        engine.unload()
        with self.assertRaises(RuntimeError):
            engine.generate("Once upon a time", max_new_tokens=5)

    def test_08_empty_and_whitespace_prompts(self) -> None:
        for bad_prompt in ("", " ", "   ", "\n\t  "):
            with self.assertRaises(ValueError):
                self.engine.generate(bad_prompt, max_new_tokens=5)

        for non_str in (None, 123, ["Once"]):
            with self.assertRaises(TypeError):
                self.engine.generate(non_str, max_new_tokens=5)  # type: ignore[arg-type]

    def test_09_unknown_characters_and_unk_telemetry(self) -> None:
        prompt_with_unknown = "Once upon a time 🚀✨"
        res = self.engine.generate(prompt_with_unknown, max_new_tokens=15, seed=42)
        self.assertIsInstance(res, GenerationResult)
        self.assertGreaterEqual(res.unk_token_count, 2)
        self.assertGreater(res.prompt_token_count, 0)
        # Generated tokens must still never contain UNK/PAD/BOS.
        self.assertNotIn(0, res.generated_token_ids)
        self.assertNotIn(1, res.generated_token_ids)
        self.assertNotIn(2, res.generated_token_ids)

    def test_10_prompts_exceeding_128_tokens(self) -> None:
        long_prompt = "Once upon a time there was a little cat named Lily. " * 25
        prompt_ids = self.engine._tokenizer.encode(long_prompt)  # type: ignore[union-attr]
        self.assertGreater(len(prompt_ids), 128)

        res = self.engine.generate(long_prompt, max_new_tokens=10, greedy=True)
        self.assertTrue(res.context_truncated)
        self.assertEqual(res.prompt_token_count, len(prompt_ids))
        self.assertLessEqual(res.num_generated_tokens, 10)
        self.assertTrue(res.full_text.startswith(long_prompt))

    def test_11_eos_handling(self) -> None:
        tokenizer = self.engine._tokenizer
        model = self.engine._model
        assert tokenizer is not None and model is not None
        eos_id = tokenizer.eos_id
        vocab_size = tokenizer.get_vocab_size()
        prompt_len = len(tokenizer.encode("Hello"))
        candidate_token = tokenizer.encode(" ")[0]

        def fake_forward(input_ids: torch.Tensor) -> torch.Tensor:
            b, t = input_ids.shape
            out = torch.full((b, t, vocab_size), -50.0)
            if t == prompt_len:
                out[:, -1, candidate_token] = 25.0
            else:
                out[:, -1, eos_id] = 25.0
            return out

        with patch.object(model, "forward", side_effect=fake_forward):
            res = self.engine.generate("Hello", max_new_tokens=20, greedy=True)

        self.assertTrue(res.stopped_on_eos)
        self.assertEqual(res.num_generated_tokens, 1)
        self.assertEqual(res.generated_token_ids, [candidate_token])
        self.assertNotIn(eos_id, res.generated_token_ids)
        self.assertEqual(res.full_text, "Hello ")

    def test_12_greedy_and_sampling_modes(self) -> None:
        greedy_a = self.engine.generate("Once upon a time", max_new_tokens=20, greedy=True, seed=1)
        greedy_b = self.engine.generate("Once upon a time", max_new_tokens=20, greedy=True, seed=999)
        self.assertEqual(greedy_a.generated_token_ids, greedy_b.generated_token_ids)

        temp_only = self.engine.generate(
            "One sunny day",
            max_new_tokens=15,
            temperature=0.8,
            top_k=None,
            top_p=None,
            seed=42,
        )
        top_k_only = self.engine.generate(
            "One sunny day",
            max_new_tokens=15,
            temperature=0.9,
            top_k=20,
            top_p=None,
            seed=42,
        )
        top_p_only = self.engine.generate(
            "One sunny day",
            max_new_tokens=15,
            temperature=0.9,
            top_k=None,
            top_p=0.9,
            seed=42,
        )
        combined = self.engine.generate(
            "One sunny day",
            max_new_tokens=15,
            temperature=0.8,
            top_k=40,
            top_p=0.9,
            seed=42,
        )
        for res in (greedy_a, temp_only, top_k_only, top_p_only, combined):
            self.assertGreater(res.num_generated_tokens, 0)
            self.assertTrue({0, 1, 2}.isdisjoint(set(res.generated_token_ids)))

    def test_13_reproducibility_with_identical_seeds(self) -> None:
        r1 = self.engine.generate("In a quiet village,", max_new_tokens=25, seed=1234)
        # Run an unrelated request with a different seed in between to ensure seed isolation.
        _ = self.engine.generate("A brave dog", max_new_tokens=15, seed=98765)
        r2 = self.engine.generate("In a quiet village,", max_new_tokens=25, seed=1234)
        self.assertEqual(r1.generated_token_ids, r2.generated_token_ids)
        self.assertEqual(r1.generated_text, r2.generated_text)

        # Identical across full unload/reload cycle.
        with TinyLMInference(checkpoint_path=BPE_CKPT, vocab_path=BPE_VOCAB) as fresh:
            r3 = fresh.generate("In a quiet village,", max_new_tokens=25, seed=1234)
        self.assertEqual(r1.generated_token_ids, r3.generated_token_ids)

    def test_14_weight_immutability_during_generation(self) -> None:
        model = self.engine._model
        assert model is not None
        self.assertFalse(model.training)
        before = {k: v.detach().clone() for k, v in model.state_dict().items()}

        _ = self.engine.generate("Once upon a time", max_new_tokens=15, greedy=True)
        _ = self.engine.generate("A small rabbit hopped", max_new_tokens=15, seed=7)

        self.assertFalse(model.training)
        for key, tensor in model.state_dict().items():
            self.assertTrue(torch.equal(before[key], tensor), f"Weight changed: {key}")

    def test_15_invalid_generation_settings(self) -> None:
        invalid_cases = [
            {"max_new_tokens": 0},
            {"max_new_tokens": -5},
            {"max_new_tokens": True},
            {"temperature": 0.0},
            {"temperature": -0.2},
            {"temperature": float("nan")},
            {"temperature": True},
            {"top_k": 0},
            {"top_k": -1},
            {"top_k": True},
            {"top_p": 0.0},
            {"top_p": 1.2},
            {"top_p": float("inf")},
            {"seed": -1},
            {"seed": True},
            {"device": "cuda"},
            {"unknown_flag": 123},
        ]
        for kwargs in invalid_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises((ValueError, TypeError)):
                    self.engine.generate("Once upon a time", **kwargs)

    def test_16_max_generation_token_limit(self) -> None:
        # Engine default max_allowed_tokens=512
        with self.assertRaises(ValueError):
            self.engine.generate("Once upon a time", max_new_tokens=513)

        # Custom configurable cap
        with TinyLMInference(
            checkpoint_path=BPE_CKPT,
            vocab_path=BPE_VOCAB,
            max_allowed_tokens=16,
        ) as capped_engine:
            with self.assertRaises(ValueError):
                capped_engine.generate("Once upon a time", max_new_tokens=17)
            res = capped_engine.generate("Once upon a time", max_new_tokens=16, greedy=True)
            self.assertLessEqual(res.num_generated_tokens, 16)

        with self.assertRaises(ValueError):
            TinyLMInference(max_allowed_tokens=True)  # type: ignore[arg-type]

    def test_17_concurrent_requests(self) -> None:
        prompts_and_seeds = [
            ("Once upon a time, a cat", 101),
            ("In the sunny garden, Lily", 202),
            ("Tom found a shiny red ball", 303),
            ("One morning, a tiny bird", 404),
            ("Once upon a time, a cat", 101),
            ("Tom found a shiny red ball", 303),
        ]
        expected = [
            self.engine.generate(prompt, max_new_tokens=16, seed=seed).generated_token_ids
            for prompt, seed in prompts_and_seeds
        ]

        def worker(item: tuple[str, int]) -> list[int]:
            prompt, seed = item
            return self.engine.generate(prompt, max_new_tokens=16, seed=seed).generated_token_ids

        with ThreadPoolExecutor(max_workers=4) as pool:
            actual = list(pool.map(worker, prompts_and_seeds))

        self.assertEqual(actual, expected)

    def test_18_cli_default_bpe_behavior(self) -> None:
        parser = build_arg_parser()
        defaults = parser.parse_args(["--prompt", "Once upon a time"])
        self.assertEqual(defaults.checkpoint, DEFAULT_CHECKPOINT_PATH)
        self.assertEqual(defaults.vocab_path, DEFAULT_VOCAB_PATH)
        self.assertEqual(defaults.tokenizer_type, "auto")

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            rc = cli_main(
                [
                    "--prompt",
                    "Once upon a time",
                    "--max-new-tokens",
                    "12",
                    "--seed",
                    "42",
                ]
            )
        self.assertEqual(rc, 0, msg=stderr_buf.getvalue())
        output = stdout_buf.getvalue()
        self.assertIn("Once upon a time", output)
        self.assertIn("tokenizer=bpe", output)

        # Subprocess check using default flags only for checkpoint/vocab
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "generation.generate",
                "--prompt",
                "Once upon a time",
                "--max-new-tokens",
                "8",
                "--greedy",
            ],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("tokenizer=bpe", proc.stdout)

    def test_19_explicit_char_94_cli_behavior(self) -> None:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            rc = cli_main(
                [
                    "--checkpoint",
                    str(CHAR_EXPANDED_CKPT),
                    "--vocab-path",
                    str(CHAR_VOCAB),
                    "--tokenizer-type",
                    "character",
                    "--prompt",
                    "Once upon a time",
                    "--max-new-tokens",
                    "15",
                    "--greedy",
                ]
            )
        self.assertEqual(rc, 0, msg=stderr_buf.getvalue())
        output = stdout_buf.getvalue()
        self.assertIn("Once upon a time", output)
        self.assertIn("tokenizer=character", output)

        # Invalid mismatch should exit cleanly with non-zero code and clear stderr message.
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            bad_rc = cli_main(
                [
                    "--checkpoint",
                    str(BPE_CKPT),
                    "--vocab-path",
                    str(CHAR_VOCAB),
                    "--prompt",
                    "Once upon a time",
                ]
            )
        self.assertEqual(bad_rc, 1)
        self.assertIn("Error:", err_buf.getvalue())

    def test_20_backward_compatibility_and_phase8_bridge(self) -> None:
        # Phase 8 helper loads both Char-94 and BPE-512 cleanly.
        model, tok, meta = load_inference_artifacts(BPE_CKPT, BPE_VOCAB, device="cpu")
        self.assertEqual(meta["step"], 3000)
        self.assertEqual(model.config.vocab_size, 512)
        self.assertEqual(tok.tokenizer_type, "bpe")

        compat_gen = TinyLMGenerator.from_checkpoint(BPE_CKPT, BPE_VOCAB, device="cpu")
        res = compat_gen.generate("Once upon a time", max_new_tokens=10, seed=42)
        direct_res = self.engine.generate("Once upon a time", max_new_tokens=10, seed=42)
        self.assertEqual(res.generated_token_ids, direct_res.generated_token_ids)
        self.assertEqual(res.generated_text, direct_res.generated_text)

        # GenerationConfig remains constructible with Phase 8 defaults.
        cfg = GenerationConfig()
        cfg.validate()


if __name__ == "__main__":
    unittest.main(verbosity=2)
