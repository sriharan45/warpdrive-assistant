"""Phase 36 regression tests for Neon Management API HTTPS enforcement and admin audit reliability."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app
from backend.config import BackendSettings, load_backend_settings
from backend.database import create_db_engine, create_session_factory
from backend.embeddings import DeterministicHashEmbeddingProvider
from backend.llm_provider import LLMGenerationRequest, LLMGenerationResult
from backend.models import EmployeeTenantDatabase, User
from backend.neon_client import NeonManagementClient
from backend.security import hash_password
from backend.tenant_crypto import encrypt_tenant_uri
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION, apply_tenant_migrations
from backend.tenant_models import (
    TenantConversation,
    TenantFeedback,
    TenantMessage,
)
from backend.tenant_router import TenantClientManager


class _MockLLM:
    provider_name = "gemini"
    model_name = "gemini-3.5-flash-lite"
    is_external = False
    max_context_tokens = 1_000_000

    def is_ready(self) -> bool:
        return True

    def generate_answer(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        return LLMGenerationResult(
            answer_text="Synthetic answer. [SOURCES: NONE]",
            provider_name=self.provider_name,
            model_name=self.model_name,
            input_tokens=20,
            output_tokens=10,
            latency_ms=4,
            finish_reason="stop",
            is_external=False,
            context_truncated=False,
        )


class TestPhase36NeonTransportSecurity(unittest.TestCase):
    def test_settings_and_env_reject_http_neon_api_base_url(self) -> None:
        for bad_url in (
            "http://console.neon.tech/api/v2",
            "HTTP://console.neon.tech/api/v2",
            "http://localhost:8080/api/v2",
            "ftp://console.neon.tech/api/v2",
            "https://",
            "https://user:secret@console.neon.tech/api/v2",
            "",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    BackendSettings(neon_api_base_url=bad_url).validate()

        with patch.dict(
            os.environ,
            {
                "TINYLM_DISABLE_DOTENV": "1",
                "NEON_API_BASE_URL": "http://console.neon.tech/api/v2",
            },
            clear=True,
        ):
            with self.assertRaises(ValueError):
                load_backend_settings(config_path=None)

    def test_neon_client_rejects_http_before_any_request_and_accepts_https_with_mock_transport(self) -> None:
        called = False

        def _fail_if_called(request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, json={"projects": []})

        for bad_url in (
            "http://console.neon.tech/api/v2",
            "http://127.0.0.1:8000/api/v2",
            "https://user:pass@console.neon.tech/api/v2",
            "",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    NeonManagementClient(
                        api_key="neon_test_key",
                        base_url=bad_url,
                        transport=httpx.MockTransport(_fail_if_called),
                    )
        self.assertFalse(called)

        # HTTPS works cleanly with mocked transport and settings loader
        with patch.dict(
            os.environ,
            {
                "TINYLM_DISABLE_DOTENV": "1",
                "NEON_API_BASE_URL": "https://console.neon.tech/api/v2/",
            },
            clear=True,
        ):
            loaded = load_backend_settings(config_path=None)
            self.assertEqual(loaded.neon_api_base_url, "https://console.neon.tech/api/v2/")

        def _ok_handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.scheme, "https")
            return httpx.Response(200, json={"projects": []})

        client = NeonManagementClient(
            api_key="neon_test_key",
            base_url="https://console.neon.tech/api/v2/",
            transport=httpx.MockTransport(_ok_handler),
        )
        with client._build_http_client() as hc:
            payload = client._request_json(hc, "GET", "/projects")
            self.assertEqual(payload, {"projects": []})

    def test_provisioning_dispatcher_defaults_disabled_and_requires_explicit_opt_in(self) -> None:
        self.assertFalse(BackendSettings().tenant_provisioning_dispatcher_enabled)

        with patch.dict(os.environ, {"TINYLM_DISABLE_DOTENV": "1"}, clear=True):
            defaults = load_backend_settings(config_path=None)
            self.assertFalse(defaults.tenant_provisioning_dispatcher_enabled)

        with patch.dict(
            os.environ,
            {
                "TINYLM_DISABLE_DOTENV": "1",
                "TENANT_PROVISIONING_DISPATCHER_ENABLED": "false",
            },
            clear=True,
        ):
            explicit_false = load_backend_settings(config_path=None)
            self.assertFalse(explicit_false.tenant_provisioning_dispatcher_enabled)

        with patch.dict(
            os.environ,
            {
                "TINYLM_DISABLE_DOTENV": "1",
                "TENANT_PROVISIONING_DISPATCHER_ENABLED": "true",
            },
            clear=True,
        ):
            explicit_true = load_backend_settings(config_path=None)
            self.assertTrue(explicit_true.tenant_provisioning_dispatcher_enabled)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            tmp_path = Path(tmpdir)
            db_url = f"sqlite:///{(tmp_path / 'disp_guard.sqlite').as_posix()}"
            cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
            cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
            cfg.set_main_option("sqlalchemy.url", db_url)
            alembic_command.upgrade(cfg, "head")

            # Even when NEON_API_KEY and DATABASE_URL are configured, default settings do NOT start a dispatcher
            with patch.dict(
                os.environ,
                {
                    "TINYLM_DISABLE_DOTENV": "1",
                    "DATABASE_URL": db_url,
                    "JWT_SECRET": "phase36_disp_jwt_secret_at_least_32chars!",
                    "NEON_API_KEY": "neon_test_key_never_used",
                    "TINYLM_ENABLE_LEGACY_GENERATE": "false",
                    "MEMORY_ENABLED": "false",
                },
                clear=True,
            ):
                loaded_default = load_backend_settings(config_path=None)
                self.assertFalse(loaded_default.tenant_provisioning_dispatcher_enabled)
                app_off = create_app(settings=loaded_default)
                with patch("backend.lifespan.TenantProvisioningDispatcher") as disp_cls:
                    with TestClient(app_off) as c_off:
                        self.assertIsNone(c_off.app.state.tenant_provisioning_dispatcher)
                    disp_cls.assert_not_called()

            # Explicit TENANT_PROVISIONING_DISPATCHER_ENABLED=true starts & stops the dispatcher cleanly
            with patch.dict(
                os.environ,
                {
                    "TINYLM_DISABLE_DOTENV": "1",
                    "DATABASE_URL": db_url,
                    "JWT_SECRET": "phase36_disp_jwt_secret_at_least_32chars!",
                    "NEON_API_KEY": "neon_test_key_never_used",
                    "TENANT_PROVISIONING_DISPATCHER_ENABLED": "true",
                    "TINYLM_ENABLE_LEGACY_GENERATE": "false",
                    "MEMORY_ENABLED": "false",
                },
                clear=True,
            ):
                loaded_on = load_backend_settings(config_path=None)
                self.assertTrue(loaded_on.tenant_provisioning_dispatcher_enabled)
                app_on = create_app(settings=loaded_on)
                with patch("backend.lifespan.TenantProvisioningDispatcher") as disp_cls:
                    with TestClient(app_on) as c_on:
                        disp_cls.assert_called_once()
                        disp_cls.return_value.start.assert_called_once()
                        self.assertIs(c_on.app.state.tenant_provisioning_dispatcher, disp_cls.return_value)
                    disp_cls.return_value.stop.assert_called_once()


class TestPhase36AdminAuditReliability(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp_path = Path(self._tmpdir.name)
        self.db_url = f"sqlite:///{(self.tmp_path / 'control.sqlite').as_posix()}"
        cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")

        self.engine = create_db_engine(self.db_url)
        self.factory = create_session_factory(self.engine)
        self.enc_key = "phase36_test_tenant_encryption_key_32chars!"
        self._cms: list[TestClient] = []
        self._mgrs: list[TenantClientManager] = []

        with self.factory() as s:
            self.admin = User(
                email="admin.p36@warpdrive.test",
                password_hash=hash_password("AdminP36Pass123!"),
                full_name="Admin P36",
                role="admin",
                is_active=True,
            )
            s.add(self.admin)
            s.commit()

    def tearDown(self) -> None:
        for mgr in reversed(self._mgrs):
            mgr.close_all()
        for cm in reversed(self._cms):
            cm.__exit__(None, None, None)
        self.engine.dispose()
        self._tmpdir.cleanup()

    def _build_client(self, *, max_cached: int = 4) -> TestClient:
        uploads = self.tmp_path / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        settings = BackendSettings(
            database_url=self.db_url,
            jwt_secret="phase36_jwt_secret_at_least_32chars_min!",
            cookie_secure=False,
            embedding_provider="deterministic",
            llm_provider="gemini",
            gemini_api_key=None,
            enable_legacy_generate=False,
            local_document_storage_dir=str(uploads),
            memory_enabled=False,
            tenant_secret_encryption_key=self.enc_key,
            tenant_pool_max_cached_clients=max_cached,
            tenant_provisioning_dispatcher_enabled=False,
        )
        app = create_app(settings=settings)
        cm = TestClient(app)
        with patch("backend.lifespan.create_llm_provider", return_value=_MockLLM()):
            client = cm.__enter__()
        self._cms.append(cm)
        app.state.embedding_provider = DeterministicHashEmbeddingProvider()
        mgr = TenantClientManager(settings=settings, max_cached_clients=max_cached)
        self._mgrs.append(mgr)
        app.state.tenant_client_manager = mgr
        return client

    def _login(self, client: TestClient, email: str, password: str) -> dict[str, str]:
        r = client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _create_tenant_employee(
        self,
        email: str,
        name: str,
        *,
        ready: bool = True,
        corrupt_uri: bool = False,
    ) -> tuple[uuid.UUID, str]:
        with self.factory() as s:
            emp = User(
                email=email,
                password_hash=hash_password("EmployeeP36Pass123!"),
                full_name=name,
                role="employee",
                is_active=True,
            )
            s.add(emp)
            s.flush()
            emp_id = emp.id
            db_file = (self.tmp_path / f"tenant_{emp_id.hex}.sqlite").as_posix()
            raw_uri = f"sqlite:///{db_file}"
            if ready and not corrupt_uri:
                apply_tenant_migrations(raw_uri)
            enc_uri = (
                "aesgcm:v1:corrupted_invalid_token"
                if corrupt_uri
                else encrypt_tenant_uri(raw_uri, encryption_key=self.enc_key, employee_id=emp_id)
            )
            s.add(
                EmployeeTenantDatabase(
                    employee_id=emp_id,
                    neon_project_id=f"proj-{emp_id.hex[:8]}",
                    neon_branch_id="br-main",
                    neon_endpoint_id="ep-rw",
                    neon_database_name="neondb",
                    neon_role_name="neondb_owner",
                    encrypted_connection_uri=enc_uri if (ready or corrupt_uri) else None,
                    schema_version=LATEST_TENANT_SCHEMA_VERSION,
                    provisioning_status="ready" if ready else "pending",
                    access_status="active",
                )
            )
            s.commit()
            return emp_id, raw_uri

    def _seed_tenant_data(
        self,
        raw_uri: str,
        emp_id: uuid.UUID,
        *,
        conversations: list[tuple[str, datetime, datetime | None, str | None]],
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Seed conversations, messages, and optional feedback directly in tenant DB; return [(conv_id, msg_id)]."""
        eng = create_db_engine(raw_uri)
        out: list[tuple[uuid.UUID, uuid.UUID]] = []
        try:
            with create_session_factory(eng)() as ts:
                for title, ts_time, deleted_at, fb_rating in conversations:
                    conv = TenantConversation(
                        employee_id=emp_id,
                        title=title,
                        created_at=ts_time,
                        updated_at=ts_time,
                        deleted_at=deleted_at,
                    )
                    ts.add(conv)
                    ts.flush()
                    u_msg = TenantMessage(
                        conversation_id=conv.id,
                        role="user",
                        content=f"Question for {title}",
                        created_at=ts_time,
                    )
                    a_msg = TenantMessage(
                        conversation_id=conv.id,
                        role="assistant",
                        content=f"Reply for {title}",
                        provider="gemini",
                        model_name="gemini-3.5-flash-lite",
                        latency_ms=10,
                        created_at=ts_time + timedelta(seconds=1),
                    )
                    ts.add_all([u_msg, a_msg])
                    ts.flush()
                    if fb_rating is not None:
                        ts.add(
                            TenantFeedback(
                                message_id=a_msg.id,
                                employee_id=emp_id,
                                rating=fb_rating,
                                reason=f"Reason {title}",
                                created_at=ts_time + timedelta(seconds=2),
                                updated_at=ts_time + timedelta(seconds=2),
                            )
                        )
                    out.append((conv.id, a_msg.id))
                ts.commit()
        finally:
            eng.dispose()
        return out

    def test_unavailable_tenant_db_fails_closed_by_default_and_supports_explicit_partial_results(self) -> None:
        base = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)
        alice_id, alice_uri = self._create_tenant_employee("alice.p36@warpdrive.test", "Alice P36")
        bob_id, _ = self._create_tenant_employee("bob.p36@warpdrive.test", "Bob P36", corrupt_uri=True)
        pending_id, _ = self._create_tenant_employee("pending.p36@warpdrive.test", "Pending P36", ready=False)

        alice_rows = self._seed_tenant_data(
            alice_uri,
            alice_id,
            conversations=[("Alice Audit Thread", base, None, "helpful")],
        )
        alice_conv_id = alice_rows[0][0]

        client = self._build_client()
        admin_h = self._login(client, "admin.p36@warpdrive.test", "AdminP36Pass123!")
        alice_h = self._login(client, "alice.p36@warpdrive.test", "EmployeeP36Pass123!")

        # Authorization still blocks non-admins even with allow_partial=true
        self.assertEqual(client.get("/api/admin/conversations?allow_partial=true", headers=alice_h).status_code, 403)
        self.assertEqual(client.get("/api/admin/feedback?allow_partial=true", headers=alice_h).status_code, 403)

        # Default strict mode fails closed with 503 instead of returning incomplete audit results as 200
        r_conv_fail = client.get("/api/admin/conversations", headers=admin_h)
        self.assertEqual(r_conv_fail.status_code, 503, r_conv_fail.text)

        r_fb_fail = client.get("/api/admin/feedback", headers=admin_h)
        self.assertEqual(r_fb_fail.status_code, 503, r_fb_fail.text)

        # Explicit unready single-employee filter fails closed with 503
        r_pending = client.get(f"/api/admin/conversations?employee_id={pending_id}", headers=admin_h)
        self.assertEqual(r_pending.status_code, 503, r_pending.text)

        # Explicit allow_partial=true returns Alice's rows with explicit partial metadata (never silent)
        r_conv_partial = client.get("/api/admin/conversations?allow_partial=true", headers=admin_h)
        self.assertEqual(r_conv_partial.status_code, 200, r_conv_partial.text)
        body = r_conv_partial.json()
        self.assertTrue(body["partial"])
        self.assertEqual(body["total"], 1)
        self.assertEqual(len(body["items"]), 1)
        self.assertEqual(body["tenants_scanned"], 1)
        self.assertEqual(body["failed_employee_count"], 1)
        self.assertEqual(body["failed_employees"][0]["employee_id"], str(bob_id))
        self.assertEqual(body["failed_employees"][0]["error_type"], "TenantEncryptionDecryptError")
        self.assertNotIn("sqlite://", r_conv_partial.text)

        r_fb_partial = client.get("/api/admin/feedback?allow_partial=true", headers=admin_h)
        self.assertEqual(r_fb_partial.status_code, 200, r_fb_partial.text)
        self.assertTrue(r_fb_partial.json()["partial"])
        self.assertEqual(r_fb_partial.json()["failed_employee_count"], 1)
        self.assertEqual(r_fb_partial.json()["total"], 1)

        # Detail lookup for an unknown UUID while Bob's DB is unavailable returns 503, NOT false 404
        missing_uuid = uuid.uuid4()
        r_detail_fail = client.get(f"/api/admin/conversations/{missing_uuid}", headers=admin_h)
        self.assertEqual(r_detail_fail.status_code, 503, r_detail_fail.text)

        # Detail lookup for Alice's healthy conversation still succeeds
        r_detail_ok = client.get(f"/api/admin/conversations/{alice_conv_id}", headers=admin_h)
        self.assertEqual(r_detail_ok.status_code, 200, r_detail_ok.text)
        self.assertEqual(r_detail_ok.json()["employee_id"], str(alice_id))

        # Missing tenant_client_manager fails closed with 503 across all three routes
        orig_mgr = client.app.state.tenant_client_manager
        client.app.state.tenant_client_manager = None
        try:
            self.assertEqual(client.get("/api/admin/conversations", headers=admin_h).status_code, 503)
            self.assertEqual(client.get(f"/api/admin/conversations/{alice_conv_id}", headers=admin_h).status_code, 503)
            self.assertEqual(client.get("/api/admin/feedback", headers=admin_h).status_code, 503)
        finally:
            client.app.state.tenant_client_manager = orig_mgr

    def test_multi_employee_totals_sorting_filtering_and_pagination(self) -> None:
        base = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
        e1_id, e1_uri = self._create_tenant_employee("e1.p36@warpdrive.test", "Emp One")
        e2_id, e2_uri = self._create_tenant_employee("e2.p36@warpdrive.test", "Emp Two")
        e3_id, e3_uri = self._create_tenant_employee("e3.p36@warpdrive.test", "Emp Three")

        # 4 conversations per employee = 12 total, interleaved timestamps (including one deleted on E2)
        self._seed_tenant_data(
            e1_uri,
            e1_id,
            conversations=[
                ("E1-T01", base + timedelta(minutes=1), None, "helpful"),
                ("E1-T04", base + timedelta(minutes=4), None, "unhelpful"),
                ("E1-T07", base + timedelta(minutes=7), None, "helpful"),
                ("E1-T10", base + timedelta(minutes=10), None, None),
            ],
        )
        self._seed_tenant_data(
            e2_uri,
            e2_id,
            conversations=[
                ("E2-T02", base + timedelta(minutes=2), None, "helpful"),
                ("E2-T05", base + timedelta(minutes=5), base + timedelta(minutes=6), "unhelpful"),
                ("E2-T08", base + timedelta(minutes=8), None, None),
                ("E2-T11", base + timedelta(minutes=11), None, "helpful"),
            ],
        )
        self._seed_tenant_data(
            e3_uri,
            e3_id,
            conversations=[
                ("E3-T03", base + timedelta(minutes=3), None, None),
                ("E3-T06", base + timedelta(minutes=6), None, "helpful"),
                ("E3-T09", base + timedelta(minutes=9), None, "unhelpful"),
                ("E3-T12", base + timedelta(minutes=12), None, "helpful"),
            ],
        )

        client = self._build_client(max_cached=2)
        admin_h = self._login(client, "admin.p36@warpdrive.test", "AdminP36Pass123!")

        # Page across small limit=3: total MUST remain 12 (not truncated to 3*3=9!)
        seen_titles: list[str] = []
        for offset in (0, 3, 6, 9):
            res = client.get(f"/api/admin/conversations?limit=3&offset={offset}", headers=admin_h)
            self.assertEqual(res.status_code, 200, res.text)
            data = res.json()
            self.assertFalse(data["partial"])
            self.assertEqual(data["total"], 12)
            self.assertEqual(data["tenant_total"], 3)
            self.assertEqual(data["tenants_scanned"], 3)
            self.assertFalse(data["has_more_tenants"])
            self.assertEqual(len(data["items"]), 3)
            seen_titles.extend(item["title"] for item in data["items"])

        expected_order = [
            "E3-T12", "E2-T11", "E1-T10",
            "E3-T09", "E2-T08", "E1-T07",
            "E3-T06", "E2-T05", "E1-T04",
            "E3-T03", "E2-T02", "E1-T01",
        ]
        self.assertEqual(seen_titles, expected_order)

        # Filtering: include_deleted=false reduces total from 12 to 11 even with limit=2
        r_active = client.get("/api/admin/conversations?include_deleted=false&limit=2&offset=0", headers=admin_h)
        self.assertEqual(r_active.status_code, 200)
        self.assertEqual(r_active.json()["total"], 11)
        self.assertEqual(len(r_active.json()["items"]), 2)

        # Filtering by search + date window
        r_search = client.get("/api/admin/conversations?search=T1&limit=2&offset=0", headers=admin_h)
        self.assertEqual(r_search.status_code, 200)
        self.assertEqual(r_search.json()["total"], 3)  # T10, T11, T12
        self.assertEqual([i["title"] for i in r_search.json()["items"]], ["E3-T12", "E2-T11"])

        # Tenant-window metadata when tenant_limit < total_ready
        r_twin = client.get("/api/admin/conversations?tenant_limit=2&tenant_offset=0&limit=50", headers=admin_h)
        self.assertEqual(r_twin.status_code, 200)
        self.assertEqual(r_twin.json()["tenant_total"], 3)
        self.assertEqual(r_twin.json()["tenants_scanned"], 2)
        self.assertTrue(r_twin.json()["has_more_tenants"])

        # Feedback pagination & totals: 9 total feedback rows (6 helpful, 3 unhelpful)
        r_fb_p1 = client.get("/api/admin/feedback?limit=2&offset=0", headers=admin_h)
        self.assertEqual(r_fb_p1.status_code, 200)
        self.assertEqual(r_fb_p1.json()["total"], 9)
        self.assertEqual(len(r_fb_p1.json()["items"]), 2)

        r_fb_helpful = client.get("/api/admin/feedback?rating=helpful&limit=2&offset=4", headers=admin_h)
        self.assertEqual(r_fb_helpful.status_code, 200)
        self.assertEqual(r_fb_helpful.json()["total"], 6)
        self.assertEqual(len(r_fb_helpful.json()["items"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
