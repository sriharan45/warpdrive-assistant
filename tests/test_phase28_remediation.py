"""Phase 28 automated tests for Vercel headers/rewrites, CSRF, TinyLM skip, proxy IP, and RAG refusal/threshold."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import RequestSizeLimitMiddleware, create_app
from backend.config import BackendSettings, load_backend_settings
from backend.database import create_db_engine, create_session_factory
from backend.embeddings import EmbeddingResult
from backend.llm_provider import LLMGenerationRequest, LLMGenerationResult
from backend.models import Document, DocumentChunk, User
from backend.rag_answer import (
    NO_EVIDENCE_RESPONSE,
    _normalize_refusal_output,
    run_rag_answer_pipeline,
)
from backend.security import extract_client_ip, hash_password
from backend.storage import build_safe_storage_key

NO_EVIDENCE_PREFIX = "[NO_EVIDENCE]"


class _FakeSemanticEmbeddingProvider:
    provider_name = "gemini"
    model_name = "gemini-embedding-001"
    dimensions = 768
    is_semantic = True

    def __init__(self, *, doc_vector: list[float], query_vector: list[float]) -> None:
        self._doc_vector = doc_vector
        self._query_vector = query_vector

    def embed_texts(self, texts: list[str], *, task_type: str = "document") -> EmbeddingResult:
        vec = self._query_vector if task_type == "query" else self._doc_vector
        return EmbeddingResult(
            vectors=[list(vec) for _ in texts],
            provider_name=self.provider_name,
            model_name=self.model_name,
            dimensions=self.dimensions,
            is_semantic=True,
        )

    def embed_query(self, query: str) -> list[float]:
        return self.embed_texts([query], task_type="query").vectors[0]


class _ScriptedLLM:
    provider_name = "gemini"
    model_name = "gemini-3.5-flash-lite"
    is_external = True
    max_context_tokens = 1_000_000

    def __init__(self, answer_text: str) -> None:
        self.answer_text = answer_text
        self.calls: list[LLMGenerationRequest] = []

    def is_ready(self) -> bool:
        return True

    def generate_answer(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        self.calls.append(request)
        return LLMGenerationResult(
            answer_text=self.answer_text,
            provider_name=self.provider_name,
            model_name=self.model_name,
            input_tokens=120,
            output_tokens=20,
            latency_ms=30,
            finish_reason="stop",
            is_external=True,
            context_truncated=False,
        )


class TestPhase28VercelAndProxyAndSettings(unittest.TestCase):
    def test_01_vercel_json_spa_rewrite_and_security_headers(self) -> None:
        vercel_path = PROJECT_ROOT / "frontend" / "vercel.json"
        self.assertTrue(vercel_path.exists(), "frontend/vercel.json must exist")
        data = json.loads(vercel_path.read_text(encoding="utf-8"))

        rewrites = data.get("rewrites", [])
        self.assertIn({"source": "/(.*)", "destination": "/index.html"}, rewrites)

        headers_entries = data.get("headers", [])
        self.assertTrue(headers_entries)
        header_map = {h["key"]: h["value"] for h in headers_entries[0]["headers"]}
        self.assertEqual(header_map.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(header_map.get("X-Frame-Options"), "DENY")
        self.assertIn("Referrer-Policy", header_map)
        self.assertIn("Permissions-Policy", header_map)
        csp = header_map.get("Content-Security-Policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

    def test_02_trusted_proxy_ip_extraction(self) -> None:
        # Untrusted direct peer must ignore spoofed X-Forwarded-For
        self.assertEqual(
            extract_client_ip(
                "198.51.100.10",
                "1.2.3.4, 5.6.7.8",
                trusted_proxy_cidrs=("10.0.0.0/8", "100.64.0.0/10"),
            ),
            "198.51.100.10",
        )
        # Trusted proxy peer walks right-to-left and strips trusted proxy hops
        self.assertEqual(
            extract_client_ip(
                "10.244.12.5",
                "203.0.113.45, 100.64.5.9, 10.244.12.5",
                trusted_proxy_cidrs=("10.0.0.0/8", "100.64.0.0/10"),
            ),
            "203.0.113.45",
        )
        # Loopback proxy trusting 127.0.0.1/32
        self.assertEqual(
            extract_client_ip(
                "127.0.0.1",
                "203.0.113.99",
                trusted_proxy_cidrs=("127.0.0.1/32",),
            ),
            "203.0.113.99",
        )
        # Settings env parsing expands 'render' into proxy CIDRs
        with patch.dict(
            os.environ,
            {
                "TRUSTED_PROXY_IPS": "render",
                "JWT_SECRET": "test-jwt-secret-key-at-least-32-bytes-long",
            },
            clear=False,
        ):
            settings = load_backend_settings()
        self.assertIn("10.0.0.0/8", settings.trusted_proxy_ips)
        self.assertIn("100.64.0.0/10", settings.trusted_proxy_ips)


class TestPhase28CSRFAndTinyLMSkip(unittest.TestCase):
    def _build_temp_db(self, tmpdir: str) -> str:
        db_url = f"sqlite:///{(Path(tmpdir) / 'p28.sqlite').as_posix()}"
        cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        alembic_command.upgrade(cfg, "head")

        engine = create_db_engine(db_url)
        factory = create_session_factory(engine)
        try:
            with factory() as s:
                s.add(
                    User(
                        email="emp@warpdrive.test",
                        password_hash=hash_password("EmpStrong123"),
                        full_name="Test Employee",
                        role="employee",
                        is_active=True,
                    )
                )
                s.commit()
        finally:
            engine.dispose()
        return db_url

    def test_01_gemini_mode_skips_tinylm_disables_generate_and_health_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_url = self._build_temp_db(tmpdir)
            settings = BackendSettings(
                database_url=db_url,
                jwt_secret="phase28-test-jwt-secret-key-min-32-bytes",
                llm_provider="gemini",
                gemini_api_key="fake-gemini-key-for-test",
                allowed_origins=("http://localhost:5173",),
            )
            self.assertFalse(settings.is_legacy_tinylm_enabled())

            # Create app without engine_factory to verify production Gemini behavior
            app = create_app(settings=settings)
            with TestClient(app) as client:
                self.assertIsNone(app.state.engine)
                self.assertTrue(app.state.tinylm_disabled)

                health = client.get("/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(
                    health.json(),
                    {"status": "ok", "model_loaded": False, "ready": True, "detail": None},
                )

                gen = client.post("/api/generate", json={"prompt": "Hello world"})
                self.assertEqual(gen.status_code, 403)
                self.assertIn("disabled", gen.json()["detail"].lower())

                # Verify torch was not imported by Gemini-mode startup in a clean process
                script = (
                    "import sys, tempfile\n"
                    "from pathlib import Path\n"
                    f"sys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
                    "from alembic import command\n"
                    "from alembic.config import Config\n"
                    "from backend.app import create_app\n"
                    "from backend.config import BackendSettings\n"
                    "from fastapi.testclient import TestClient\n"
                    "with tempfile.TemporaryDirectory() as td:\n"
                    "    url = f'sqlite:///{(Path(td) / \"sub.sqlite\").as_posix()}'\n"
                    f"    cfg = Config({str(PROJECT_ROOT / 'alembic.ini')!r})\n"
                    f"    cfg.set_main_option('script_location', {str(PROJECT_ROOT / 'alembic')!r})\n"
                    "    cfg.set_main_option('sqlalchemy.url', url)\n"
                    "    command.upgrade(cfg, 'head')\n"
                    "    s = BackendSettings(database_url=url, jwt_secret='x'*40, llm_provider='gemini', gemini_api_key='fake')\n"
                    "    app = create_app(settings=s)\n"
                    "    with TestClient(app) as c:\n"
                    "        assert c.get('/health').status_code == 200\n"
                    "assert 'torch' not in sys.modules, 'torch must not be imported in Gemini mode'\n"
                )
                proc = subprocess.run(
                    [sys.executable, "-c", script],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"Clean-process torch import check failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}",
                )

    def test_02_refresh_and_logout_csrf_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_url = self._build_temp_db(tmpdir)
            settings = BackendSettings(
                database_url=db_url,
                jwt_secret="phase28-csrf-jwt-secret-key-min-32-bytes",
                llm_provider="gemini",
                gemini_api_key="fake-gemini-key-for-test",
                allowed_origins=("https://app.warpdrive.test",),
                cookie_secure=True,
            )
            app = create_app(settings=settings)
            with TestClient(app, base_url="https://api.warpdrive.test") as client:
                login = client.post(
                    "/api/auth/login",
                    json={"email": "emp@warpdrive.test", "password": "EmpStrong123"},
                )
                self.assertEqual(login.status_code, 200, login.text)
                self.assertIn("warpdrive_refresh_token", client.cookies)
                refresh_cookie_before = client.cookies.get("warpdrive_refresh_token")

                # Bad Origin rejected
                r_bad_origin = client.post(
                    "/api/auth/refresh",
                    headers={"Origin": "https://evil.com", "X-Requested-With": "WarpDrive"},
                )
                self.assertEqual(r_bad_origin.status_code, 403)

                # Null Origin rejected
                r_null_origin = client.post(
                    "/api/auth/refresh",
                    headers={"Origin": "null", "X-Requested-With": "WarpDrive"},
                )
                self.assertEqual(r_null_origin.status_code, 403)

                # Untrusted Referer rejected
                r_bad_ref = client.post(
                    "/api/auth/logout",
                    headers={"Referer": "https://evil.com/phish", "X-Requested-With": "WarpDrive"},
                )
                self.assertEqual(r_bad_ref.status_code, 403)

                # Cookie_secure=True request without Origin/Referer/X-Requested-With rejected
                r_missing_headers = client.post("/api/auth/refresh")
                self.assertEqual(r_missing_headers.status_code, 403)

                # Cookie_secure=True request with X-Requested-With only, no Origin/Referer -> rejected when neither Origin nor Referer in HTTPS cross-site SPA? Wait: X-Requested-With without Origin succeeds in same-origin or allowed Origin+header:
                # Let's check exact behavior: allowed Origin + X-Requested-With succeeds
                r_ok_refresh = client.post(
                    "/api/auth/refresh",
                    headers={
                        "Origin": "https://app.warpdrive.test",
                        "X-Requested-With": "WarpDrive",
                    },
                )
                self.assertEqual(r_ok_refresh.status_code, 200, r_ok_refresh.text)
                refresh_payload = r_ok_refresh.json()
                self.assertIn("access_token", refresh_payload)
                self.assertNotIn("refresh_token", refresh_payload)
                self.assertIn("warpdrive_refresh_token", client.cookies)
                self.assertNotEqual(
                    client.cookies.get("warpdrive_refresh_token"),
                    refresh_cookie_before,
                    "successful refresh must rotate the HttpOnly cookie",
                )

                # Sec-Fetch-Site: cross-site without X-Requested-With rejected even with allowed Referer
                r_cross_site = client.post(
                    "/api/auth/logout",
                    headers={
                        "Origin": "https://app.warpdrive.test",
                        "Sec-Fetch-Site": "cross-site",
                    },
                )
                self.assertEqual(r_cross_site.status_code, 403)

                # Valid logout with allowed Origin and X-Requested-With
                r_ok_logout = client.post(
                    "/api/auth/logout",
                    headers={
                        "Origin": "https://app.warpdrive.test",
                        "X-Requested-With": "WarpDrive",
                    },
                )
                self.assertEqual(r_ok_logout.status_code, 200, r_ok_logout.text)


class TestPhase64RequestBodyReplay(unittest.TestCase):
    def test_request_body_replay_preserves_chunked_messages(self) -> None:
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


    def test_request_size_limit_still_rejects_declared_and_streamed_oversize(self) -> None:
        async def run_declared() -> list[dict]:
            sent: list[dict] = []

            async def inner_app(_scope, _receive, _send) -> None:
                raise AssertionError("Inner app must not run for an oversized declared body.")

            async def receive() -> dict:
                raise AssertionError("Content-Length rejection must happen before body receive.")

            async def send(message: dict) -> None:
                sent.append(message)

            middleware = RequestSizeLimitMiddleware(inner_app, max_bytes=100)
            await middleware(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/api/generate",
                    "headers": [(b"content-length", b"101")],
                },
                receive,
                send,
            )
            return sent

        async def run_streamed() -> list[dict]:
            sent: list[dict] = []
            chunks = [
                {"type": "http.request", "body": b"a" * 60, "more_body": True},
                {"type": "http.request", "body": b"b" * 41, "more_body": False},
            ]

            async def inner_app(_scope, _receive, _send) -> None:
                raise AssertionError("Inner app must not run for an oversized streamed body.")

            async def receive() -> dict:
                return chunks.pop(0)

            async def send(message: dict) -> None:
                sent.append(message)

            middleware = RequestSizeLimitMiddleware(inner_app, max_bytes=100)
            await middleware(
                {"type": "http", "method": "POST", "path": "/api/generate", "headers": []},
                receive,
                send,
            )
            return sent

        declared_messages = asyncio.run(run_declared())
        streamed_messages = asyncio.run(run_streamed())
        self.assertEqual(declared_messages[0]["status"], 413)
        self.assertEqual(streamed_messages[0]["status"], 413)
        self.assertIn(b"payload_too_large", declared_messages[1]["body"])
        self.assertIn(b"payload_too_large", streamed_messages[1]["body"])





class TestPhase28RAGThresholdAndRefusal(unittest.TestCase):
    def test_01_refusal_normalization_preserves_premise_correction(self) -> None:
        cleaned, is_refusal = _normalize_refusal_output(
            f"{NO_EVIDENCE_PREFIX} I could not find any policy about free yachts."
        )
        self.assertTrue(is_refusal)
        self.assertFalse(cleaned.startswith(NO_EVIDENCE_PREFIX))

        _, pure_refusal = _normalize_refusal_output(NO_EVIDENCE_RESPONSE)
        self.assertTrue(pure_refusal)

        premise_text = (
            "Your premise that employees receive unlimited meal reimbursements is incorrect. "
            "According to the Travel Policy, daily meals are capped at $75."
        )
        cleaned_p, is_refusal_p = _normalize_refusal_output(premise_text)
        self.assertFalse(is_refusal_p)
        self.assertEqual(cleaned_p, premise_text)

    def test_02_semantic_threshold_floor_and_spurious_citation_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_url = f"sqlite:///{(Path(tmpdir) / 'p28_rag.sqlite').as_posix()}"
            cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
            cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
            cfg.set_main_option("sqlalchemy.url", db_url)
            alembic_command.upgrade(cfg, "head")

            engine = create_db_engine(db_url)
            factory = create_session_factory(engine)
            try:
                doc_vec = [1.0] + [0.0] * 767
                # Weak similarity query vector (~0.30 cosine similarity -> passes 0.15, fails 0.58)
                low_sim_q = [0.30, (1.0 - 0.30**2) ** 0.5] + [0.0] * 766
                # High similarity query vector (~0.95 cosine similarity -> passes 0.58)
                high_sim_q = [0.95, (1.0 - 0.95**2) ** 0.5] + [0.0] * 766

                with factory() as s:
                    admin = User(
                        email="admin@warp.local",
                        password_hash=hash_password("AdminPass123"),
                        full_name="Admin",
                        role="admin",
                    )
                    s.add(admin)
                    s.flush()
                    doc = Document(
                        title="Travel Policy",
                        original_filename="travel.txt",
                        storage_key=build_safe_storage_key(uuid.uuid4(), "a" * 64, "txt"),
                        file_type="txt",
                        file_size=120,
                        checksum="a" * 64,
                        status="indexed",
                        uploaded_by=admin.id,
                    )
                    s.add(doc)
                    s.flush()
                    s.add(
                        DocumentChunk(
                            document_id=doc.id,
                            chunk_index=0,
                            content="Daily travel meals are capped at $75.",
                            embedding=doc_vec,
                            token_count=9,
                            metadata_json={"page_number": 1, "section_heading": "Meals"},
                        )
                    )
                    s.commit()

                    # Case A: Semantic floor 0.58 filters out ~0.30 weak match BEFORE calling LLM
                    low_embedder = _FakeSemanticEmbeddingProvider(
                        doc_vector=doc_vec,
                        query_vector=low_sim_q,
                    )
                    llm_a = _ScriptedLLM("Should not be called")
                    res_a = run_rag_answer_pipeline(
                        session=s,
                        question="What is the office pet policy?",
                        embedding_provider=low_embedder,  # type: ignore[arg-type]
                        llm_provider=llm_a,  # type: ignore[arg-type]
                        history=[],
                        min_similarity=0.15,
                        semantic_min_similarity=0.58,
                    )
                    self.assertFalse(res_a.has_evidence)
                    self.assertEqual(res_a.usage_status, "no_evidence")
                    self.assertEqual(res_a.citations, [])
                    self.assertEqual(len(llm_a.calls), 0)

                    # Case B: High similarity passes floor, but LLM returns [NO_EVIDENCE] -> suppress citations
                    high_embedder = _FakeSemanticEmbeddingProvider(
                        doc_vector=doc_vec,
                        query_vector=high_sim_q,
                    )
                    llm_b = _ScriptedLLM(
                        f"{NO_EVIDENCE_PREFIX} The available documents do not mention yacht charters."
                    )
                    res_b = run_rag_answer_pipeline(
                        session=s,
                        question="Are yacht charters covered?",
                        embedding_provider=high_embedder,  # type: ignore[arg-type]
                        llm_provider=llm_b,  # type: ignore[arg-type]
                        history=[],
                        min_similarity=0.15,
                        semantic_min_similarity=0.58,
                    )
                    self.assertFalse(res_b.has_evidence)
                    self.assertEqual(res_b.usage_status, "no_evidence")
                    self.assertEqual(res_b.citations, [])
                    self.assertNotIn(NO_EVIDENCE_PREFIX, res_b.answer_text)

                    # Case C: High similarity premise correction keeps citations
                    llm_c = _ScriptedLLM(
                        "Your premise that travel meals are unlimited is incorrect. "
                        "According to Document 1, daily meals are capped at $75."
                    )
                    res_c = run_rag_answer_pipeline(
                        session=s,
                        question="Why are travel meals unlimited?",
                        embedding_provider=high_embedder,  # type: ignore[arg-type]
                        llm_provider=llm_c,  # type: ignore[arg-type]
                        history=[],
                        min_similarity=0.15,
                        semantic_min_similarity=0.58,
                    )
                    self.assertTrue(res_c.has_evidence)
                    self.assertEqual(res_c.usage_status, "success")
                    self.assertEqual(len(res_c.citations), 1)
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
