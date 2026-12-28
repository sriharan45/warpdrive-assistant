"""Comprehensive unit and integration tests for TinyLM FastAPI backend (Phase 18)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import RequestSizeLimitMiddleware, create_app  # noqa: E402
from backend.config import BackendSettings, load_backend_settings  # noqa: E402
from backend.lifespan import RequestCapacityGuard  # noqa: E402
from generation.engine import GenerationConfig, GenerationResult  # noqa: E402


class FakeEngine:
    """Lightweight deterministic mock matching TinyLMInference interface."""

    def __init__(self, fail_on_load: bool = False, delay_event: threading.Event | None = None, raise_exc: Exception | None = None) -> None:
        self.fail_on_load = fail_on_load
        self.delay_event = delay_event
        self.raise_exc = raise_exc
        self.load_calls = 0
        self.unload_calls = 0
        self.generate_calls: list[tuple[str, GenerationConfig]] = []
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load(self) -> FakeEngine:
        self.load_calls += 1
        if self.fail_on_load:
            raise FileNotFoundError(r"C:\TinyLM\checkpoints\missing\secret.pt")
        self._loaded = True
        return self

    def unload(self) -> bool:
        self.unload_calls += 1
        was = self._loaded
        self._loaded = False
        return was

    def status(self) -> dict:
        return {
            "loaded": self._loaded,
            "checkpoint_path": r"C:\TinyLM\checkpoints\bpe_512\best.pt",
            "vocab_path": r"C:\TinyLM\tokenizer\bpe_vocab.json",
            "merges_path": r"C:\TinyLM\tokenizer\bpe_merges.txt",
            "device": "cpu",
            "max_allowed_tokens": 512,
            "tokenizer_type": "bpe" if self._loaded else None,
            "vocab_size": 512 if self._loaded else None,
            "context_length": 128 if self._loaded else None,
            "parameter_count": 940800 if self._loaded else None,
            "checkpoint_step": 3000 if self._loaded else None,
        }

    def generate(self, prompt: str, config: GenerationConfig | None = None) -> GenerationResult:
        if not self._loaded:
            raise RuntimeError("Engine is not loaded.")
        if self.delay_event is not None:
            self.delay_event.wait(timeout=5.0)
        if self.raise_exc is not None:
            raise self.raise_exc

        cfg = config or GenerationConfig()
        self.generate_calls.append((prompt, cfg))
        return GenerationResult(
            prompt=prompt,
            generated_text=" mocked story.",
            full_text=prompt + " mocked story.",
            generated_token_ids=[10, 11, 12],
            num_generated_tokens=3,
            stopped_on_eos=False,
            elapsed_sec=0.01,
            tokens_per_sec=300.0,
            prompt_token_count=4,
            context_truncated=False,
            unk_token_count=0,
            tokenizer_type="bpe",
            checkpoint_step=3000,
        )


class TestBackendLifecycleAndMockedAPI(unittest.TestCase):
    """Fast deterministic backend tests using FakeEngine."""

    def test_01_startup_single_load_and_shutdown_unload(self) -> None:
        fake = FakeEngine()
        app = create_app(engine_factory=lambda _cfg: fake)
        with TestClient(app) as client:
            self.assertEqual(fake.load_calls, 1)
            self.assertEqual(fake.unload_calls, 0)
            r1 = client.post("/api/generate", json={"prompt": "Once upon a time"})
            r2 = client.post("/api/generate", json={"prompt": "Another prompt"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(fake.load_calls, 1)

        self.assertEqual(fake.unload_calls, 1)
        self.assertIsNone(app.state.engine)

    def test_02_health_ready_and_failed_load(self) -> None:
        ready_app = create_app(engine_factory=lambda _cfg: FakeEngine())
        with TestClient(ready_app) as client:
            res = client.get("/health")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), {"status": "ok", "model_loaded": True, "ready": True, "detail": None})

        bad_app = create_app(engine_factory=lambda _cfg: FakeEngine(fail_on_load=True))
        with TestClient(bad_app) as client:
            res = client.get("/health")
            self.assertEqual(res.status_code, 503)
            body = res.json()
            self.assertEqual(body["status"], "degraded")
            self.assertFalse(body["model_loaded"])
            self.assertFalse(body["ready"])
            self.assertNotIn("C:\\", res.text)
            self.assertNotIn("secret.pt", res.text)

    def test_03_status_metadata_and_no_filesystem_path_leak(self) -> None:
        app = create_app(engine_factory=lambda _cfg: FakeEngine())
        with TestClient(app) as client:
            res = client.get("/api/model/status")
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertTrue(body["loaded"])
            self.assertEqual(body["tokenizer_type"], "bpe")
            self.assertEqual(body["vocab_size"], 512)
            self.assertEqual(body["context_length"], 128)
            self.assertEqual(body["parameter_count"], 940800)
            self.assertEqual(body["checkpoint_step"], 3000)
            self.assertEqual(body["default_generation"]["max_new_tokens"], 120)
            self.assertEqual(body["default_generation"]["temperature"], 0.8)
            self.assertEqual(body["default_generation"]["top_k"], 40)
            self.assertEqual(body["default_generation"]["top_p"], 0.9)
            self.assertEqual(body["default_generation"]["seed"], 42)
            for forbidden in ("C:\\", "checkpoints", "tokenizer/", "bpe_vocab.json", "bpe_merges.txt"):
                self.assertNotIn(forbidden, res.text)

    def test_04_default_generation_parameters_forwarded(self) -> None:
        fake = FakeEngine()
        app = create_app(engine_factory=lambda _cfg: fake)
        with TestClient(app) as client:
            res = client.post("/api/generate", json={"prompt": "Hello world"})
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertEqual(body["generated_token_count"], 3)
            self.assertEqual(body["checkpoint_step"], 3000)
            self.assertEqual(len(fake.generate_calls), 1)
            _, used_cfg = fake.generate_calls[0]
            self.assertEqual(used_cfg.max_new_tokens, 120)
            self.assertEqual(used_cfg.temperature, 0.8)
            self.assertEqual(used_cfg.top_k, 40)
            self.assertEqual(used_cfg.top_p, 0.9)
            self.assertFalse(used_cfg.greedy)
            self.assertEqual(used_cfg.seed, 42)

    def test_05_validation_rejections_and_limits(self) -> None:
        settings = replace(load_backend_settings(), max_prompt_chars=4000, max_allowed_tokens=512)
        fake = FakeEngine()
        app = create_app(settings=settings, engine_factory=lambda _cfg: fake)
        with TestClient(app) as client:
            bad_payloads = [
                {"prompt": ""},
                {"prompt": "   \n\t "},
                {"prompt": "Hi", "unexpected": 123},
                {"prompt": "Hi", "max_new_tokens": True},
                {"prompt": "Hi", "seed": False},
                {"prompt": "Hi", "top_k": True},
                {"prompt": "Hi", "temperature": True},
                {"prompt": "Hi", "top_p": True},
                {"prompt": "Hi", "max_new_tokens": 0},
                {"prompt": "Hi", "max_new_tokens": 513},
                {"prompt": "Hi", "temperature": 0.0},
                {"prompt": "Hi", "temperature": 2.5},
                {"prompt": "Hi", "top_k": 0},
                {"prompt": "Hi", "top_k": 513},
                {"prompt": "Hi", "top_p": 0.0},
                {"prompt": "Hi", "top_p": 1.1},
                {"prompt": "Hi", "seed": -1},
                {"prompt": "Hi", "greedy": "yes"},
                {"prompt": "x" * 4001},
            ]
            for payload in bad_payloads:
                with self.subTest(payload=list(payload.keys())):
                    r = client.post("/api/generate", json=payload)
                    self.assertEqual(r.status_code, 422, msg=r.text)
                    self.assertEqual(r.json()["error_code"], "validation_error")

            self.assertEqual(app.state.capacity_guard.in_flight, 0)

        # Lower configurable max_prompt_chars and max_allowed_tokens enforcement
        base_cfg = load_backend_settings()
        bad_tight = replace(base_cfg, max_allowed_tokens=20)
        with self.assertRaises(ValueError):
            bad_tight.validate()

        tight = replace(
            base_cfg,
            max_prompt_chars=10,
            max_allowed_tokens=20,
            default_generation=replace(base_cfg.default_generation, max_new_tokens=10),
        )
        app2 = create_app(settings=tight, engine_factory=lambda _cfg: FakeEngine())
        with TestClient(app2) as client:
            r_len = client.post("/api/generate", json={"prompt": "x" * 11})
            self.assertEqual(r_len.status_code, 422)
            r_tok = client.post("/api/generate", json={"prompt": "ok", "max_new_tokens": 21})
            self.assertEqual(r_tok.status_code, 422)

    def test_06_request_body_size_limit_content_length_and_chunked(self) -> None:
        small_limit = replace(load_backend_settings(), max_request_bytes=256)
        app = create_app(settings=small_limit, engine_factory=lambda _cfg: FakeEngine())
        with TestClient(app) as client:
            oversized = json.dumps({"prompt": "a" * 300}).encode("utf-8")

            # 1) Normal request with Content-Length
            r_declared = client.post(
                "/api/generate",
                content=oversized,
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(r_declared.status_code, 413)
            self.assertEqual(r_declared.json()["error_code"], "payload_too_large")

            # 2) Chunked/streamed body without Content-Length
            def chunk_stream():
                for i in range(0, len(oversized), 32):
                    yield oversized[i : i + 32]

            r_chunked = client.post(
                "/api/generate",
                content=chunk_stream(),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(r_chunked.status_code, 413)
            self.assertEqual(r_chunked.json()["error_code"], "payload_too_large")

        # 3) Direct ASGI chunked verification explicitly omitting Content-Length header
        async def run_direct_asgi_chunked() -> list[dict]:
            sent_messages: list[dict] = []

            async def inner_app(_scope, _receive, _send) -> None:
                raise AssertionError("Inner app should not execute on oversized chunked request.")

            mw = RequestSizeLimitMiddleware(inner_app, max_bytes=100)
            chunks = [
                {"type": "http.request", "body": b"a" * 60, "more_body": True},
                {"type": "http.request", "body": b"b" * 60, "more_body": False},
            ]

            async def fake_receive():
                return chunks.pop(0)

            async def fake_send(msg: dict) -> None:
                sent_messages.append(msg)

            await mw(
                {"type": "http", "method": "POST", "path": "/api/generate", "headers": []},
                fake_receive,
                fake_send,
            )
            return sent_messages

        msgs = asyncio.run(run_direct_asgi_chunked())
        self.assertEqual(msgs[0]["status"], 413)

    def test_07_cors_preflight_behavior(self) -> None:
        app = create_app(engine_factory=lambda _cfg: FakeEngine())
        with TestClient(app) as client:
            allowed = client.options(
                "/api/generate",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type",
                },
            )
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(allowed.headers.get("access-control-allow-origin"), "http://localhost:5173")

            disallowed = client.options(
                "/api/generate",
                headers={
                    "Origin": "http://untrusted.example.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            self.assertNotIn("access-control-allow-origin", disallowed.headers)

    def test_08_unavailable_engine_and_sanitized_errors(self) -> None:
        # Startup failure -> 503 across status & generate
        bad_app = create_app(engine_factory=lambda _cfg: FakeEngine(fail_on_load=True))
        with TestClient(bad_app) as client:
            self.assertEqual(client.get("/api/model/status").status_code, 503)
            r_gen = client.post("/api/generate", json={"prompt": "Hello"})
            self.assertEqual(r_gen.status_code, 503)
            self.assertNotIn("C:\\", r_gen.text)

        # Unhandled exception -> sanitized 500, capacity released
        err_engine = FakeEngine(raise_exc=ZeroDivisionError(r"C:\secret\internal\traceback"))
        err_app = create_app(engine_factory=lambda _cfg: err_engine)
        with TestClient(err_app, raise_server_exceptions=False) as client:
            r500 = client.post("/api/generate", json={"prompt": "Hello"})
            self.assertEqual(r500.status_code, 500)
            self.assertEqual(r500.json(), {"detail": "Internal server error.", "error_code": "internal_error"})
            self.assertEqual(err_app.state.capacity_guard.in_flight, 0)

        # ValueError inside engine -> 400 and capacity released
        val_engine = FakeEngine(raise_exc=ValueError("Bad token parameter"))
        val_app = create_app(engine_factory=lambda _cfg: val_engine)
        with TestClient(val_app) as client:
            r400 = client.post("/api/generate", json={"prompt": "Hello"})
            self.assertEqual(r400.status_code, 400)
            self.assertEqual(r400.json()["error_code"], "bad_request")
            self.assertEqual(val_app.state.capacity_guard.in_flight, 0)

    def test_09_bounded_concurrency_and_capacity_release(self) -> None:
        gate = threading.Event()
        slow_engine = FakeEngine(delay_event=gate)
        capped_settings = replace(load_backend_settings(), max_concurrent_requests=2)
        app = create_app(settings=capped_settings, engine_factory=lambda _cfg: slow_engine)

        with TestClient(app) as client:
            def call_generate() -> int:
                return client.post("/api/generate", json={"prompt": "Once upon a time"}).status_code

            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = [pool.submit(call_generate) for _ in range(3)]
                # Wait briefly until at least 2 requests occupy the capacity slots.
                deadline = threading.Event()
                while app.state.capacity_guard.in_flight < 2:
                    deadline.wait(0.01)
                # Ensure all 3 submitted requests have executed / hit capacity check.
                deadline.wait(0.05)
                gate.set()
                codes = sorted(f.result() for f in futures)

            self.assertEqual(codes, [200, 200, 429])
            self.assertEqual(app.state.capacity_guard.in_flight, 0)

            # Subsequent request works cleanly after overflow.
            r_after = client.post("/api/generate", json={"prompt": "Once upon a time"})
            self.assertEqual(r_after.status_code, 200)
            self.assertEqual(app.state.capacity_guard.in_flight, 0)

        # Direct guard cancellation release verification
        guard = RequestCapacityGuard(1)
        self.assertTrue(guard.try_acquire())
        try:
            try:
                raise asyncio.CancelledError()
            finally:
                guard.release()
        except asyncio.CancelledError:
            pass
        self.assertEqual(guard.in_flight, 0)

    def test_10_env_override_settings_loaded(self) -> None:
        with patch.dict(
            os.environ,
            {
                "TINYLM_PORT": "8099",
                "TINYLM_MAX_ALLOWED_TOKENS": "256",
                "TINYLM_ALLOWED_ORIGINS": "http://localhost:4173,https://app.example.com",
            },
            clear=False,
        ):
            cfg: BackendSettings = load_backend_settings()
            self.assertEqual(cfg.port, 8099)
            self.assertEqual(cfg.max_allowed_tokens, 256)
            self.assertEqual(cfg.allowed_origins, ("http://localhost:4173", "https://app.example.com"))


    def test_08_request_body_replay_preserves_chunked_messages(self) -> None:
        async def run_direct_asgi() -> tuple[list[tuple[bytes, bool]], list[dict]]:
            delivered: list[tuple[bytes, bool]] = []
            sent_messages: list[dict] = []

            async def inner_app(_scope, inner_receive, inner_send) -> None:
                while True:
                    message = await inner_receive()
                    if message.get("type") != "http.request":
                        break
                    delivered.append(
                        (message.get("body", b""), bool(message.get("more_body", False)))
                    )
                    if not message.get("more_body", False):
                        break
                await inner_send({
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [],
                })
                await inner_send({
                    "type": "http.response.body",
                    "body": b"",
                    "more_body": False,
                })

            chunks = [
                {"type": "http.request", "body": b"first", "more_body": True},
                {"type": "http.request", "body": b"second", "more_body": False},
            ]

            async def fake_receive() -> dict:
                if chunks:
                    return chunks.pop(0)
                return {"type": "http.disconnect"}

            async def fake_send(message: dict) -> None:
                sent_messages.append(message)

            middleware = RequestSizeLimitMiddleware(inner_app, max_bytes=100)
            await middleware(
                {"type": "http", "method": "POST", "path": "/api/generate", "headers": []},
                fake_receive,
                fake_send,
            )
            return delivered, sent_messages

        delivered, sent_messages = asyncio.run(run_direct_asgi())
        self.assertEqual(delivered, [(b"first", True), (b"second", False)])
        self.assertEqual(sent_messages[0]["status"], 204)



class TestBackendRealModelIntegration(unittest.TestCase):
    """Real BPE-512 model integration tests executed against a single shared TestClient."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_app()
        cls.client = TestClient(cls.app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.__exit__(None, None, None)

    def test_01_real_health_and_status(self) -> None:
        r_health = self.client.get("/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertTrue(r_health.json()["ready"])

        r_status = self.client.get("/api/model/status")
        self.assertEqual(r_status.status_code, 200)
        st = r_status.json()
        self.assertEqual(st["tokenizer_type"], "bpe")
        self.assertEqual(st["vocab_size"], 512)
        self.assertEqual(st["parameter_count"], 940800)
        self.assertEqual(st["checkpoint_step"], 3000)
        self.assertNotIn("C:\\", r_status.text)
        self.assertNotIn("checkpoints", r_status.text)

    def test_02_real_generate_and_seed_reproducibility(self) -> None:
        payload = {"prompt": "Once upon a time", "max_new_tokens": 25, "seed": 42}
        r1 = self.client.post("/api/generate", json=payload)
        r2 = self.client.post("/api/generate", json=payload)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)

        b1 = r1.json()
        b2 = r2.json()
        required_keys = {
            "generated_text",
            "prompt",
            "generated_token_count",
            "tokenizer_type",
            "elapsed_sec",
            "tokens_per_sec",
            "stopped_on_eos",
            "context_truncated",
            "checkpoint_step",
        }
        self.assertTrue(required_keys.issubset(set(b1.keys())))
        self.assertEqual(b1["generated_text"], b2["generated_text"])
        self.assertEqual(b1["generated_token_count"], b2["generated_token_count"])
        self.assertGreater(b1["generated_token_count"], 0)
        self.assertEqual(b1["tokenizer_type"], "bpe")
        self.assertEqual(b1["checkpoint_step"], 3000)
        self.assertFalse(b1["context_truncated"])

    def test_03_real_truncation_unk_and_greedy_sampling(self) -> None:
        long_prompt = "Once upon a time, a little girl named Lily walked in the forest. " * 12
        r_trunc = self.client.post(
            "/api/generate",
            json={"prompt": long_prompt, "max_new_tokens": 15, "greedy": True},
        )
        self.assertEqual(r_trunc.status_code, 200)
        trunc_body = r_trunc.json()
        self.assertTrue(trunc_body["context_truncated"])
        self.assertGreater(trunc_body["prompt_token_count"], 128)

        r_unk = self.client.post(
            "/api/generate",
            json={
                "prompt": "Once upon a time 🚀✨",
                "max_new_tokens": 15,
                "temperature": 0.7,
                "top_k": 20,
                "top_p": 0.9,
                "seed": 7,
            },
        )
        self.assertEqual(r_unk.status_code, 200)
        self.assertEqual(r_unk.json()["unk_token_count"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
