"""Phase 34 tests for physical Neon database-per-employee provisioning, encryption, lifecycle & routing."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import httpx
from sqlalchemy import inspect, text

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app
from backend.backfill_tenant_chat import backfill_historical_chat_to_tenants, main as backfill_main
from backend.config import BackendSettings, load_backend_settings
from backend.database import create_db_engine, create_session_factory
from backend.embeddings import DeterministicHashEmbeddingProvider
from backend.llm_provider import LLMGenerationRequest, LLMGenerationResult
from backend.memory_classifier import MemoryClassifier
from backend.memory_service import Mem0EmployeeMemoryService
from backend.models import (
    AuditLog,
    Conversation,
    Document,
    DocumentChunk,
    EmployeeTenantDatabase,
    Feedback,
    Message,
    MessageCitation,
    TenantProvisioningJob,
    UsageEvent,
    User,
)
from backend.neon_client import NeonAPIError, NeonManagementClient
from backend.security import hash_password
from backend.storage import build_safe_storage_key
from backend.temporary_memory_service import TemporaryMemoryService
from backend.tenant_crypto import (
    TenantEncryptionConfigError,
    TenantEncryptionDecryptError,
    decrypt_tenant_uri,
    encrypt_tenant_uri,
    redact_connection_uris,
)
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION, apply_tenant_migrations
from backend.tenant_models import (
    TenantBase,
    TenantConversation,
    TenantFeedback,
    TenantMessage,
    TenantMessageCitation,
    TenantPrivateConversationNote,
    TenantSchemaMigration,
    TenantTemporaryMemory,
)
from backend.tenant_provisioning_service import TenantProvisioningDispatcher, TenantProvisioningService
from backend.tenant_router import TenantAccessSuspendedError, TenantClientManager


class _FakeNeonAPIHarness:
    """Mock Neon Management API v2 server backed by isolated per-tenant SQLite DB paths."""

    def __init__(self, tmpdir: Path) -> None:
        self._tmpdir = tmpdir
        self.projects_by_id: dict[str, dict] = {}
        self.project_id_by_name: dict[str, str] = {}
        self.post_project_calls = 0
        self.list_project_calls = 0
        self.get_uri_calls = 0
        self.delete_calls = 0
        self.fail_next_post = False
        self.omit_inline_uris_on_create = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v2")
        method = request.method.upper()

        if method == "DELETE":
            self.delete_calls += 1
            return httpx.Response(500, json={"message": "Tenant project deletion must not be called automatically"})

        if method == "GET" and path == "/projects":
            self.list_project_calls += 1
            search = (request.url.params.get("search") or "").strip()
            matches = [
                proj
                for name, pid in self.project_id_by_name.items()
                if not search or search in name
                for proj in [self.projects_by_id[pid]]
            ]
            return httpx.Response(200, json={"projects": matches})

        if method == "POST" and path == "/projects":
            self.post_project_calls += 1
            if self.fail_next_post:
                self.fail_next_post = False
                return httpx.Response(503, json={"message": "Neon upstream temporarily unavailable"})

            body = json.loads(request.content.decode("utf-8"))
            spec = body.get("project") or {}
            name = str(spec.get("name") or f"proj-{len(self.projects_by_id)+1}")
            pid = f"ep-neon-{uuid.uuid4().hex[:10]}"
            bid = f"br-main-{uuid.uuid4().hex[:8]}"
            eid = f"ep-rw-{uuid.uuid4().hex[:8]}"
            db_file = (self._tmpdir / f"{pid}.sqlite").as_posix()
            conn_uri = f"sqlite:///{db_file}"

            proj_record = {
                "id": pid,
                "name": name,
                "pg_version": spec.get("pg_version", 17),
                "branch_id": bid,
                "endpoint_id": eid,
                "connection_uri": conn_uri,
            }
            self.projects_by_id[pid] = proj_record
            self.project_id_by_name[name] = pid

            payload: dict = {
                "project": {"id": pid, "name": name, "pg_version": proj_record["pg_version"]},
                "branch": {"id": bid, "project_id": pid, "name": "main", "default": True},
                "endpoints": [{"id": eid, "project_id": pid, "branch_id": bid, "type": "read_write"}],
                "databases": [{"id": 1, "branch_id": bid, "name": "neondb", "owner_name": "neondb_owner"}],
                "roles": [{"branch_id": bid, "name": "neondb_owner"}],
            }
            if not self.omit_inline_uris_on_create:
                payload["connection_uris"] = [{"connection_uri": conn_uri}]
            return httpx.Response(201, json=payload)

        parts = [p for p in path.split("/") if p]
        if parts and parts[0] == "projects" and len(parts) >= 2:
            pid = parts[1]
            proj = self.projects_by_id.get(pid)
            if proj is None:
                return httpx.Response(404, json={"message": "Project not found"})
            if len(parts) == 2 and method == "GET":
                return httpx.Response(200, json={"project": {"id": pid, "name": proj["name"]}})
            if len(parts) == 3 and parts[2] == "branches" and method == "GET":
                return httpx.Response(
                    200,
                    json={"branches": [{"id": proj["branch_id"], "name": "main", "default": True}]},
                )
            if len(parts) == 3 and parts[2] == "endpoints" and method == "GET":
                return httpx.Response(
                    200,
                    json={"endpoints": [{"id": proj["endpoint_id"], "branch_id": proj["branch_id"]}]},
                )
            if len(parts) == 3 and parts[2] == "connection_uri" and method == "GET":
                self.get_uri_calls += 1
                return httpx.Response(200, json={"uri": proj["connection_uri"]})
            if len(parts) == 5 and parts[2] == "branches" and parts[4] == "databases" and method == "GET":
                return httpx.Response(
                    200,
                    json={"databases": [{"name": "neondb", "owner_name": "neondb_owner"}]},
                )

        return httpx.Response(404, json={"message": f"Unhandled mock route: {method} {path}"})


class _TrackableFakeMem0:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.closed = False

    def add(self, messages, *, user_id=None, metadata=None, infer=True, **kwargs):
        text = messages[0]["content"] if isinstance(messages, list) else str(messages)
        if text.startswith("[Message date:") and "]" in text:
            text = text.split("]", 1)[1].strip()
        mid = str(uuid.uuid4())
        now_iso = datetime.now(timezone.utc).isoformat()
        self.rows[mid] = {
            "id": mid,
            "user_id": str(user_id),
            "memory": text,
            "metadata": dict(metadata or {}),
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        return {"results": [{"id": mid, "memory": text, "event": "ADD"}]}

    def search(self, query: str, *, top_k: int = 10, filters=None, threshold: float = 0.1, **kwargs):
        uid = str((filters or {}).get("user_id") or "")
        return {
            "results": [
                {**rec, "score": 0.9}
                for rec in self.rows.values()
                if rec["user_id"] == uid
            ][:top_k]
        }

    def get_all(self, *, filters=None, top_k: int = 20, **kwargs):
        uid = str((filters or {}).get("user_id") or "")
        return {"results": [dict(r) for r in self.rows.values() if r["user_id"] == uid][:top_k]}

    def get(self, memory_id: str):
        rec = self.rows.get(str(memory_id))
        return dict(rec) if rec else None

    def delete(self, memory_id: str):
        self.rows.pop(str(memory_id), None)

    def close(self) -> None:
        self.closed = True


class _TrackableMemoryService(Mem0EmployeeMemoryService):
    def __init__(self, store: _TrackableFakeMem0) -> None:
        super().__init__(memory_client=store)
        self._store = store

    def close(self) -> None:
        self._store.close()


class _TenantMockLLM:
    # This mock generates in-process and makes no provider/network request.
    provider_name = "test-local"
    model_name = "test-local-mock"
    is_external = False
    max_context_tokens = 1_000_000

    def __init__(self) -> None:
        self.calls: list[LLMGenerationRequest] = []
        self.handler = None

    def is_ready(self) -> bool:
        return True

    def generate_answer(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        self.calls.append(request)
        text = self.handler(request) if self.handler else "Answer. [SOURCES: NONE]"
        return LLMGenerationResult(
            answer_text=text,
            provider_name=self.provider_name,
            model_name=self.model_name,
            input_tokens=60,
            output_tokens=20,
            latency_ms=8,
            finish_reason="stop",
            is_external=False,
            context_truncated=False,
        )


class TestPhase34NeonTenantIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.db_url = f"sqlite:///{(self.tmp_path / 'control.sqlite').as_posix()}"
        cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")

        self.engine = create_db_engine(self.db_url)
        self.factory = create_session_factory(self.engine)
        self.embedder = DeterministicHashEmbeddingProvider()
        self.enc_key = "test_tenant_encryption_key_32_characters_min!"
        self.neon_harness = _FakeNeonAPIHarness(self.tmp_path)
        self.mem_stores_by_uri: dict[str, _TrackableFakeMem0] = {}
        self._cms: list[TestClient] = []
        self._mgrs: list[TenantClientManager] = []

        with self.factory() as s:
            self.admin = User(
                email="admin.tenant@warpdrive.test",
                password_hash=hash_password("AdminStrong123"),
                full_name="Admin User",
                role="admin",
                is_active=True,
            )
            s.add(self.admin)
            s.commit()
            self.admin_id = self.admin.id

    def tearDown(self) -> None:
        for mgr in reversed(self._mgrs):
            mgr.close_all()
        for cm in reversed(self._cms):
            cm.__exit__(None, None, None)
        self.engine.dispose()
        self._tmpdir.cleanup()

    def _build_client(
        self,
        *,
        memory_enabled: bool = True,
        max_cached: int = 16,
        dispatcher_enabled: bool = False,
    ) -> tuple[TestClient, _TenantMockLLM]:
        uploads = self.tmp_path / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        settings = BackendSettings(
            database_url=self.db_url,
            jwt_secret="phase34_neon_jwt_secret_at_least_32chars!",
            cookie_secure=False,
            expose_dev_invite_url=True,
            embedding_provider="deterministic",
            llm_provider="gemini",
            gemini_api_key="test-key",
            local_document_storage_dir=str(uploads),
            rag_min_similarity=0.0,
            memory_enabled=memory_enabled,
            neon_api_key="neon_api_secret_test_only",
            tenant_secret_encryption_key=self.enc_key,
            tenant_pool_max_cached_clients=max_cached,
            tenant_provisioning_dispatcher_enabled=dispatcher_enabled,
        )
        app = create_app(settings=settings)
        cm = TestClient(app)
        client = cm.__enter__()
        self._cms.append(cm)

        llm = _TenantMockLLM()
        app.state.embedding_provider = self.embedder
        app.state.llm_provider = llm
        app.state.llm_error = None

        neon_client = NeonManagementClient(
            api_key="neon_api_secret_test_only",
            transport=httpx.MockTransport(self.neon_harness.handler),
        )
        app.state.tenant_provisioning_service = TenantProvisioningService(
            neon_client=neon_client,
            encryption_key=self.enc_key,
        )
        if memory_enabled:
            def _mem_factory(raw_uri: str, _emp_id: str, _s: BackendSettings):
                store = self.mem_stores_by_uri.setdefault(raw_uri, _TrackableFakeMem0())
                return _TrackableMemoryService(store)

            mgr = TenantClientManager(
                settings=settings,
                max_cached_clients=max_cached,
                tenant_memory_factory=_mem_factory,
            )
            self._mgrs.append(mgr)
            app.state.tenant_client_manager = mgr
            app.state.temporary_memory_service = TemporaryMemoryService(default_retention_days=7, default_top_k=5)
            app.state.memory_classifier = MemoryClassifier(json_caller=None)
        return client, llm

    def _login(self, client: TestClient, email: str, password: str) -> dict[str, str]:
        r = client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _seed_policy_doc(self) -> None:
        with self.factory() as s:
            checksum = "c" * 64
            text = "WarpDrive Policy: Planned leave requests require 2 working days advance notice and manager approval."
            doc = Document(
                title="WarpDrive Leave Policy",
                original_filename="leave.txt",
                storage_key=build_safe_storage_key(uuid.uuid4(), checksum, "txt"),
                file_type="txt",
                file_size=len(text),
                checksum=checksum,
                status="indexed",
                uploaded_by=self.admin_id,
            )
            s.add(doc)
            s.flush()
            vec = self.embedder.embed_texts([text], task_type="document").vectors[0]
            s.add(
                DocumentChunk(
                    document_id=doc.id,
                    chunk_index=0,
                    content=text,
                    embedding=vec,
                    token_count=len(text.split()),
                    metadata_json={"page_number": 1},
                )
            )
            s.commit()

    def test_01_encryption_at_rest_and_aad_employee_binding(self) -> None:
        emp_a = uuid.uuid4()
        emp_b = uuid.uuid4()
        raw_uri = "postgresql://neondb_owner:SuperSecretPass!@ep-test-123.neon.tech/neondb?sslmode=require"

        token = encrypt_tenant_uri(raw_uri, encryption_key=self.enc_key, employee_id=emp_a)
        self.assertTrue(token.startswith("aesgcm:v1:"))
        self.assertNotIn("SuperSecretPass", token)
        self.assertNotIn("ep-test-123", token)

        self.assertEqual(decrypt_tenant_uri(token, encryption_key=self.enc_key, employee_id=emp_a), raw_uri)
        with self.assertRaises(TenantEncryptionDecryptError):
            decrypt_tenant_uri(token, encryption_key=self.enc_key, employee_id=emp_b)
        with self.assertRaises(TenantEncryptionConfigError):
            encrypt_tenant_uri(raw_uri, encryption_key="short", employee_id=emp_a)

        redacted = redact_connection_uris(f"Failed connect postgresql://user:pass@host/db Bearer secret_tok_123")
        self.assertNotIn("pass", redacted)
        self.assertNotIn("secret_tok_123", redacted)

    def test_02_provisioning_triggered_on_activation_only_not_on_invite(self) -> None:
        client, _ = self._build_client()
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        # Approving/inviting must NOT create any Neon project
        approve = client.post(
            "/api/admin/employees/approve",
            headers=admin_h,
            json={"email": "alice.new@warpdrive.test"},
        )
        self.assertEqual(approve.status_code, 201, approve.text)
        code = approve.json()["activation_code"]
        self.assertEqual(self.neon_harness.post_project_calls, 0)
        with self.factory() as s:
            self.assertEqual(s.query(EmployeeTenantDatabase).count(), 0)

        # Completing activation is NON-BLOCKING: persists outbox job as 'pending' with 0 inline Neon POST calls
        act = client.post(
            "/api/auth/employee/activate",
            json={
                "email": "alice.new@warpdrive.test",
                "activation_code": code,
                "full_name": "Alice New",
                "password": "AliceStrongPass123",
            },
        )
        self.assertEqual(act.status_code, 200, act.text)
        self.assertEqual(act.json()["tenant_provisioning_status"], "pending")
        self.assertEqual(self.neon_harness.post_project_calls, 0)
        alice_h = {"Authorization": f"Bearer {act.json()['access_token']}"}

        # While pending, chat MUST fail closed with HTTP 503
        self.assertEqual(
            client.post("/api/chat/ask", headers=alice_h, json={"question": "Hello?"}).status_code,
            503,
        )

        with self.factory() as s:
            reg = s.query(EmployeeTenantDatabase).one()
            self.assertEqual(reg.provisioning_status, "pending")
            job = s.query(TenantProvisioningJob).one()
            self.assertEqual(job.status, "pending")
            self.assertEqual(job.attempts, 0)

            # Asynchronous dispatcher / reconciliation creates ONE dedicated Neon project
            stats = client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
            s.commit()
            self.assertEqual(stats["ready"], 1)
            self.assertEqual(self.neon_harness.post_project_calls, 1)

            s.refresh(reg)
            s.refresh(job)
            self.assertEqual(reg.provisioning_status, "ready")
            self.assertEqual(reg.access_status, "active")
            self.assertEqual(reg.schema_version, LATEST_TENANT_SCHEMA_VERSION)
            self.assertIsNotNone(reg.encrypted_connection_uri)
            self.assertNotIn("sqlite:///", reg.encrypted_connection_uri)
            self.assertEqual(job.status, "completed")
            self.assertEqual(job.attempts, 1)

    def test_03_04_idempotent_retry_reconciliation_and_graceful_failure(self) -> None:
        client, llm = self._build_client()
        self._seed_policy_doc()
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        approve = client.post(
            "/api/admin/employees/approve",
            headers=admin_h,
            json={"email": "bob.retry@warpdrive.test"},
        )
        code = approve.json()["activation_code"]

        # Activation succeeds immediately without calling Neon; then simulate transient Neon API 503 during async job run
        act = client.post(
            "/api/auth/employee/activate",
            json={
                "email": "bob.retry@warpdrive.test",
                "activation_code": code,
                "full_name": "Bob Retry",
                "password": "BobStrongPass123",
            },
        )
        # Activation succeeds durably in 'pending' state with 0 blocking Neon calls
        self.assertEqual(act.status_code, 200, act.text)
        self.assertEqual(act.json()["tenant_provisioning_status"], "pending")
        self.assertEqual(self.neon_harness.post_project_calls, 0)
        bob_h = {"Authorization": f"Bearer {act.json()['access_token']}"}
        bob_id = uuid.UUID(act.json()["user"]["id"])

        self.neon_harness.fail_next_post = True
        with self.factory() as s:
            client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
            s.commit()

        with self.factory() as s:
            reg = s.query(EmployeeTenantDatabase).filter_by(employee_id=bob_id).one()
            self.assertEqual(reg.provisioning_status, "failed")
            self.assertIsNotNone(reg.last_error)
            self.assertNotIn("neon_api_secret_test_only", reg.last_error or "")
            job = s.query(TenantProvisioningJob).filter_by(employee_id=bob_id).one()
            self.assertEqual(job.status, "failed")
            self.assertIsNotNone(job.next_retry_at)

        # Chat /ask MUST fail closed with HTTP 503 while tenant DB failed (never return unpersisted chat)
        calls_before_fail = len(llm.calls)
        llm.handler = lambda req: "Leave requires 2 working days notice and manager approval. [SOURCES: 1]"
        rag_fail_res = client.post(
            "/api/chat/ask",
            headers=bob_h,
            json={"question": "What notice is needed for leave?"},
        )
        self.assertEqual(rag_fail_res.status_code, 503)
        self.assertEqual(len(llm.calls), calls_before_fail)

        # Reconcile failed job -> creates 1 project, then calling reconcile/provision again creates 0 more
        neon_client = NeonManagementClient(
            api_key="neon_api_secret_test_only",
            transport=httpx.MockTransport(self.neon_harness.handler),
        )
        prov = TenantProvisioningService(neon_client=neon_client, encryption_key=self.enc_key)
        with self.factory() as s:
            stats1 = prov.reconcile_due_jobs(s, force=True)
            s.commit()
            self.assertEqual(stats1["ready"], 1)
            calls_after_ready = self.neon_harness.post_project_calls

            # Once tenant DB is ready, /api/chat/ask succeeds AND persists inside Bob's tenant DB
            rag_ok = client.post(
                "/api/chat/ask",
                headers=bob_h,
                json={"question": "What notice is needed for leave?"},
            )
            self.assertEqual(rag_ok.status_code, 200, rag_ok.text)
            self.assertTrue(rag_ok.json()["grounded"])
            self.assertEqual(len(rag_ok.json()["citations"]), 1)

            # Simulate lost control-plane row metadata or duplicate invocation -> reconciles existing Neon project by name
            prov.provision_employee(s, employee_id=bob_id)
            s.commit()
            self.assertEqual(self.neon_harness.post_project_calls, calls_after_ready)
            # Direct NeonManagementClient reconciliation with existing name finds existing project without POST
            res = neon_client.ensure_employee_project(employee_id=bob_id)
            self.assertTrue(res.already_existed)
            self.assertEqual(self.neon_harness.post_project_calls, calls_after_ready)

    def test_05_physical_isolation_persistence_restart_and_bounded_cache(self) -> None:
        client, llm = self._build_client(max_cached=2)
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        def _create_active_employee(email: str, name: str) -> tuple[uuid.UUID, dict[str, str]]:
            ap = client.post("/api/admin/employees/approve", headers=admin_h, json={"email": email})
            ac = ap.json()["activation_code"]
            act = client.post(
                "/api/auth/employee/activate",
                json={"email": email, "activation_code": ac, "full_name": name, "password": "EmployeePass123"},
            )
            self.assertEqual(act.status_code, 200)
            with self.factory() as s:
                client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
                s.commit()
            return uuid.UUID(act.json()["user"]["id"]), {"Authorization": f"Bearer {act.json()['access_token']}"}

        alice_id, alice_h = _create_active_employee("alice.iso@warpdrive.test", "Alice Iso")
        bob_id, bob_h = _create_active_employee("bob.iso@warpdrive.test", "Bob Iso")
        carol_id, carol_h = _create_active_employee("carol.iso@warpdrive.test", "Carol Iso")

        # Save permanent + temporary memory as Alice
        r_perm = client.post(
            "/api/memories",
            headers=alice_h,
            json={"category": "permanent", "content": "Employee name is Alice Iso"},
        )
        self.assertEqual(r_perm.status_code, 201)
        r_temp = client.post(
            "/api/memories",
            headers=alice_h,
            json={"category": "temporary", "content": "Finish Q4 roadmap slides", "memory_type": "task"},
        )
        self.assertEqual(r_temp.status_code, 201)
        alice_temp_id = r_temp.json()["id"]

        # Physically verify Alice's DB URI != Bob's DB URI and Bob's DB has 0 rows
        with self.factory() as s:
            t_alice = s.query(EmployeeTenantDatabase).filter_by(employee_id=alice_id).one()
            t_bob = s.query(EmployeeTenantDatabase).filter_by(employee_id=bob_id).one()
            self.assertNotEqual(t_alice.neon_project_id, t_bob.neon_project_id)
            uri_a = decrypt_tenant_uri(t_alice.encrypted_connection_uri, encryption_key=self.enc_key, employee_id=alice_id)
            uri_b = decrypt_tenant_uri(t_bob.encrypted_connection_uri, encryption_key=self.enc_key, employee_id=bob_id)
            self.assertNotEqual(uri_a, uri_b)
            self.assertEqual(len(self.mem_stores_by_uri[uri_a].rows), 1)
            self.assertNotIn(uri_b, self.mem_stores_by_uri)

        # Bob sees 0 memories & cannot delete Alice's memory ID
        self.assertEqual(client.get("/api/memories", headers=bob_h).json()["total"], 0)
        self.assertEqual(client.delete(f"/api/memories/{alice_temp_id}", headers=bob_h).status_code, 404)

        # Carol hits bounded LRU cache (max_cached=2 -> Alice evicted and Mem0 store closed)
        client.get("/api/memories", headers=carol_h)
        mgr = client.app.state.tenant_client_manager
        self.assertLessEqual(mgr.cached_count, 2)
        self.assertTrue(self.mem_stores_by_uri[uri_a].closed)

        # Simulate full backend restart: fresh app + TestClient recovers Alice's memories from physical tenant DB
        self.mem_stores_by_uri[uri_a].closed = False
        restarted_client, restarted_llm = self._build_client(max_cached=2)
        alice_h2 = self._login(restarted_client, "alice.iso@warpdrive.test", "EmployeePass123")
        restarted_llm.handler = lambda req: "Your name is Alice Iso. [SOURCES: NONE]"
        ask_res = restarted_client.post("/api/chat/ask", headers=alice_h2, json={"question": "What is my name?"})
        self.assertEqual(ask_res.status_code, 200)
        self.assertIn("Alice Iso", ask_res.json()["answer"])
        self.assertEqual(restarted_llm.calls, [])
        self.assertEqual(ask_res.json()["citations"], [])

        # Even after client restart, Bob asks the same question and gets zero memories (physically isolated)
        bob_h2 = self._login(restarted_client, "bob.iso@warpdrive.test", "EmployeePass123")
        bob_ask = restarted_client.post("/api/chat/ask", headers=bob_h2, json={"question": "What is my name?"})
        self.assertEqual(bob_ask.status_code, 200)
        self.assertEqual(bob_ask.json()["citations"], [])

    def test_07_suspension_blocks_access_without_deleting_neon_project(self) -> None:
        client, _ = self._build_client()
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")
        ap = client.post("/api/admin/employees/approve", headers=admin_h, json={"email": "dan.susp@warpdrive.test"})
        act = client.post(
            "/api/auth/employee/activate",
            json={
                "email": "dan.susp@warpdrive.test",
                "activation_code": ap.json()["activation_code"],
                "full_name": "Dan Susp",
                "password": "DanStrongPass123",
            },
        )
        dan_id = uuid.UUID(act.json()["user"]["id"])
        dan_h = {"Authorization": f"Bearer {act.json()['access_token']}"}
        with self.factory() as s:
            client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
            s.commit()
        client.post("/api/memories", headers=dan_h, json={"category": "temporary", "content": "Keep across suspension"})

        # Suspend Dan -> tenant access blocked, Neon project preserved (0 delete calls!)
        susp = client.post(f"/api/admin/employees/{dan_id}/suspend", headers=admin_h)
        self.assertEqual(susp.status_code, 200)
        self.assertEqual(self.neon_harness.delete_calls, 0)
        with self.factory() as s:
            reg = s.query(EmployeeTenantDatabase).filter_by(employee_id=dan_id).one()
            self.assertEqual(reg.access_status, "suspended")
            self.assertIsNotNone(reg.neon_project_id)

        # Even direct router lookup raises TenantAccessSuspendedError
        with self.factory() as s:
            with self.assertRaises(TenantAccessSuspendedError):
                client.app.state.tenant_client_manager.resolve_for_employee(s, employee_id=dan_id)

        # Dan's HTTP token fails
        self.assertIn(client.get("/api/memories", headers=dan_h).status_code, {401, 403})

        # Reactivate restores access to preserved DB and temporary memory
        react = client.post(f"/api/admin/employees/{dan_id}/reactivate", headers=admin_h)
        self.assertEqual(react.status_code, 200)
        dan_h2 = self._login(client, "dan.susp@warpdrive.test", "DanStrongPass123")
        listed = client.get("/api/memories", headers=dan_h2)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["total"], 1)
        self.assertEqual(listed.json()["memories"][0]["content"], "Keep across suspension")

    def test_08_idempotent_bootstrap_and_default_flag_off(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            defaults = load_backend_settings(config_path=None)
            self.assertFalse(defaults.memory_enabled)

        neon_client = NeonManagementClient(
            api_key="neon_api_secret_test_only",
            transport=httpx.MockTransport(self.neon_harness.handler),
        )
        prov = TenantProvisioningService(neon_client=neon_client, encryption_key=self.enc_key)
        with self.factory() as s:
            # Add pre-existing active test employee without tenant DB yet
            legacy_emp = User(
                email="legacy.test@warpdrive.test",
                password_hash=hash_password("LegacyPass123"),
                full_name="Legacy Active",
                role="employee",
                is_active=True,
            )
            s.add(legacy_emp)
            s.commit()

            first = prov.bootstrap_active_accounts(s, roles=("employee", "admin"))
            s.commit()
            self.assertEqual(first["total"], 2)
            self.assertEqual(first["ready"], 2)
            calls_after_first = self.neon_harness.post_project_calls

            second = prov.bootstrap_active_accounts(s, roles=("employee", "admin"))
            s.commit()
            self.assertEqual(second["ready"], 2)
            self.assertEqual(self.neon_harness.post_project_calls, calls_after_first)

    def test_09_full_chat_history_citations_feedback_soft_delete_isolated_and_survive_restart(self) -> None:
        client, llm = self._build_client(memory_enabled=False)
        self._seed_policy_doc()
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        def _activate(email: str, name: str) -> tuple[uuid.UUID, dict[str, str]]:
            ap = client.post("/api/admin/employees/approve", headers=admin_h, json={"email": email})
            ac = ap.json()["activation_code"]
            act = client.post(
                "/api/auth/employee/activate",
                json={"email": email, "activation_code": ac, "full_name": name, "password": "EmpStrongPass123"},
            )
            self.assertEqual(act.status_code, 200, act.text)
            with self.factory() as s:
                client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
                s.commit()
            return uuid.UUID(act.json()["user"]["id"]), {"Authorization": f"Bearer {act.json()['access_token']}"}

        alice_id, alice_h = _activate("alice.chat@warpdrive.test", "Alice Chat")
        bob_id, bob_h = _activate("bob.chat@warpdrive.test", "Bob Chat")

        llm.handler = lambda req: "Planned leave requires 2 working days advance notice and manager approval. [SOURCES: 1]"
        ask1 = client.post(
            "/api/chat/ask",
            headers=alice_h,
            json={"question": "What notice is needed for planned leave?"},
        )
        self.assertEqual(ask1.status_code, 200, ask1.text)
        conv_id = ask1.json()["conversation_id"]
        msg_id = ask1.json()["assistant_message_id"]
        self.assertEqual(len(ask1.json()["citations"]), 1)

        # Follow-up in same conversation + feedback
        ask2 = client.post(
            "/api/chat/ask",
            headers=alice_h,
            json={"question": "And does it need approval?", "conversation_id": conv_id},
        )
        self.assertEqual(ask2.status_code, 200)
        self.assertIn("What notice is needed for planned leave?", [t.content for t in llm.calls[-1].history])

        fb_res = client.post(
            f"/api/chat/messages/{msg_id}/feedback",
            headers=alice_h,
            json={"rating": "helpful", "reason": "Clear policy answer"},
        )
        self.assertEqual(fb_res.status_code, 201, fb_res.text)

        # Control plane has ZERO copied conversations, messages, citations, or feedback!
        with self.factory() as s:
            self.assertEqual(s.query(Conversation).count(), 0)
            self.assertEqual(s.query(Message).count(), 0)
            self.assertEqual(s.query(MessageCitation).count(), 0)
            self.assertEqual(s.query(Feedback).count(), 0)
            # Only aggregate telemetry is in central usage_events
            self.assertEqual(s.query(UsageEvent).filter_by(feedback_rating="helpful").count(), 1)

            t_bob = s.query(EmployeeTenantDatabase).filter_by(employee_id=bob_id).one()
            bob_uri = decrypt_tenant_uri(t_bob.encrypted_connection_uri, encryption_key=self.enc_key, employee_id=bob_id)
        bob_eng = create_db_engine(bob_uri)
        try:
            with create_session_factory(bob_eng)() as bs:
                self.assertEqual(bs.query(TenantConversation).count(), 0)
                self.assertEqual(bs.query(TenantMessage).count(), 0)
        finally:
            bob_eng.dispose()

        # Bob receives 404 across all conversation, message, citation, and feedback endpoints even with Alice's UUIDs
        self.assertEqual(client.get("/api/chat/conversations", headers=bob_h).json()["total"], 0)
        self.assertEqual(client.get(f"/api/chat/conversations/{conv_id}", headers=bob_h).status_code, 404)
        self.assertEqual(
            client.patch(f"/api/chat/conversations/{conv_id}", headers=bob_h, json={"title": "Stolen"}).status_code,
            404,
        )
        self.assertEqual(client.delete(f"/api/chat/conversations/{conv_id}", headers=bob_h).status_code, 404)
        self.assertEqual(client.get(f"/api/chat/messages/{msg_id}/citations", headers=bob_h).status_code, 404)
        self.assertEqual(
            client.post(f"/api/chat/messages/{msg_id}/feedback", headers=bob_h, json={"rating": "helpful"}).status_code,
            404,
        )

        # Delete central policy document -> Alice's citation snapshot still survives inside her tenant DB
        with self.factory() as s:
            doc = s.query(Document).one()
            s.delete(doc)
            s.commit()

        # Simulate backend restart -> history & citation snapshots still load cleanly for Alice
        restarted_client, _ = self._build_client(memory_enabled=False)
        alice_h2 = self._login(restarted_client, "alice.chat@warpdrive.test", "EmpStrongPass123")
        detail = restarted_client.get(f"/api/chat/conversations/{conv_id}", headers=alice_h2)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(len(detail.json()["messages"]), 4)
        self.assertEqual(detail.json()["messages"][1]["citations"][0]["document_title"], "WarpDrive Leave Policy")
        self.assertEqual(detail.json()["messages"][1]["feedback"]["rating"], "helpful")

        # Soft delete hides from Alice and logs only redacted metadata in central AuditLog
        del_res = restarted_client.delete(f"/api/chat/conversations/{conv_id}", headers=alice_h2)
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(restarted_client.get("/api/chat/conversations", headers=alice_h2).json()["total"], 0)
        with self.factory() as s:
            audit = s.query(AuditLog).filter_by(action="conversation.soft_deleted").one()
            self.assertEqual(audit.target_id, conv_id)
            self.assertNotIn("What notice", json.dumps(audit.metadata_json))

        # Central analytics overview uses aggregate UsageEvent counts without reading tenant chat text
        admin_h2 = self._login(restarted_client, "admin.tenant@warpdrive.test", "AdminStrong123")
        ov = restarted_client.get("/api/admin/overview", headers=admin_h2).json()
        self.assertEqual(ov["total_questions"], 2)
        self.assertEqual(ov["helpful_feedback_count"], 1)

    def test_10_neon_readiness_polling_success_and_retryable_timeout(self) -> None:
        emp_id = uuid.uuid4()
        op_calls = 0
        branch_calls = 0
        endpoint_calls = 0

        def _slow_ready_handler(request: httpx.Request) -> httpx.Response:
            nonlocal op_calls, branch_calls, endpoint_calls
            path = request.url.path.removeprefix("/api/v2")
            if request.method == "GET" and path == "/projects":
                return httpx.Response(200, json={"projects": []})
            if request.method == "POST" and path == "/projects":
                return httpx.Response(
                    201,
                    json={
                        "project": {"id": "proj-poll-1", "name": NeonManagementClient.deterministic_project_name(emp_id)},
                        "branch": {"id": "br-poll-1", "name": "main", "current_state": "init", "pending_state": "ready"},
                        "endpoints": [{"id": "ep-poll-1", "branch_id": "br-poll-1", "current_state": "init"}],
                        "databases": [{"name": "neondb"}],
                        "roles": [{"name": "neondb_owner"}],
                        "operations": [{"id": "op-1", "status": "running"}],
                        "connection_uris": [{"connection_uri": "postgresql://u:p@h/neondb"}],
                    },
                )
            if path == "/projects/proj-poll-1/operations/op-1":
                op_calls += 1
                st = "running" if op_calls < 2 else "finished"
                return httpx.Response(200, json={"operation": {"id": "op-1", "status": st}})
            if path == "/projects/proj-poll-1/branches":
                branch_calls += 1
                st = "init" if branch_calls < 2 else "ready"
                pend = "ready" if st == "init" else ""
                return httpx.Response(200, json={"branches": [{"id": "br-poll-1", "default": True, "current_state": st, "pending_state": pend}]})
            if path == "/projects/proj-poll-1/endpoints":
                endpoint_calls += 1
                st = "init" if endpoint_calls < 2 else "active"
                return httpx.Response(200, json={"endpoints": [{"id": "ep-poll-1", "branch_id": "br-poll-1", "current_state": st}]})
            return httpx.Response(404, json={})

        sleeps: list[float] = []
        cli_ok = NeonManagementClient(
            api_key="k",
            readiness_timeout_seconds=5.0,
            readiness_poll_interval_seconds=0.05,
            sleep_fn=sleeps.append,
            transport=httpx.MockTransport(_slow_ready_handler),
        )
        res = cli_ok.ensure_employee_project(employee_id=emp_id)
        self.assertEqual(res.project_id, "proj-poll-1")
        self.assertGreaterEqual(len(sleeps), 2)

        def _never_ready_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path.removeprefix("/api/v2")
            if request.method == "GET" and path == "/projects":
                return httpx.Response(200, json={"projects": []})
            if request.method == "POST" and path == "/projects":
                return httpx.Response(
                    201,
                    json={
                        "project": {"id": "proj-timeout-1"},
                        "branch": {"id": "br-t-1", "current_state": "init", "pending_state": "ready"},
                        "endpoints": [{"id": "ep-t-1", "current_state": "init"}],
                        "operations": [{"id": "op-t-1", "status": "running"}],
                    },
                )
            if "operations" in path:
                return httpx.Response(200, json={"operation": {"id": "op-t-1", "status": "running"}})
            if "branches" in path:
                return httpx.Response(200, json={"branches": [{"id": "br-t-1", "current_state": "init"}]})
            if "endpoints" in path:
                return httpx.Response(200, json={"endpoints": [{"id": "ep-t-1", "current_state": "init"}]})
            return httpx.Response(404, json={})

        cli_timeout = NeonManagementClient(
            api_key="k",
            readiness_timeout_seconds=0.08,
            readiness_poll_interval_seconds=0.02,
            transport=httpx.MockTransport(_never_ready_handler),
        )
        with self.assertRaises(NeonAPIError) as ctx:
            cli_timeout.ensure_employee_project(employee_id=emp_id)
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(ctx.exception.project_id, "proj-timeout-1")

    def test_11_automatic_retry_dispatcher_recovers_failed_activation(self) -> None:
        with self.factory() as s:
            emp = User(
                email="auto.retry@warpdrive.test",
                password_hash=hash_password("RetryStrong123"),
                full_name="Auto Retry Emp",
                role="employee",
                is_active=True,
            )
            s.add(emp)
            s.commit()
            emp_id = emp.id

        self.neon_harness.fail_next_post = True
        neon_client = NeonManagementClient(
            api_key="neon_api_secret_test_only",
            transport=httpx.MockTransport(self.neon_harness.handler),
        )
        prov = TenantProvisioningService(neon_client=neon_client, encryption_key=self.enc_key)

        with self.factory() as s:
            reg = prov.provision_employee(s, employee_id=emp_id)
            self.assertEqual(reg.provisioning_status, "failed")
            # Simulate backoff due now so automatic background dispatcher picks it up cleanly
            job = s.query(TenantProvisioningJob).filter_by(employee_id=emp_id).one()
            job.next_retry_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
            s.commit()

        dispatcher = TenantProvisioningDispatcher(
            session_factory=self.factory,
            provisioning_service=prov,
            poll_interval_seconds=0.05,
        )
        dispatcher.start()
        try:
            deadline = time.monotonic() + 3.0
            ready = False
            while time.monotonic() < deadline:
                with self.factory() as s:
                    reg = s.query(EmployeeTenantDatabase).filter_by(employee_id=emp_id).one()
                    if reg.provisioning_status == "ready":
                        ready = True
                        break
                time.sleep(0.05)
            self.assertTrue(ready, "Dispatcher did not automatically retry and complete provisioning")
        finally:
            dispatcher.stop(timeout=2.0)

    def test_12_atomic_job_claim_prevents_concurrent_duplicate_neon_projects(self) -> None:
        with self.factory() as s:
            emp = User(
                email="conc.claim@warpdrive.test",
                password_hash=hash_password("ConcStrong123"),
                full_name="Concurrent Emp",
                role="employee",
                is_active=True,
            )
            s.add(emp)
            s.commit()
            emp_id = emp.id

        neon_client = NeonManagementClient(
            api_key="neon_api_secret_test_only",
            transport=httpx.MockTransport(self.neon_harness.handler),
        )
        prov = TenantProvisioningService(neon_client=neon_client, encryption_key=self.enc_key)
        with self.factory() as s:
            prov.enqueue_for_employee(s, employee_id=emp_id)
            s.commit()

        def _worker(_idx: int) -> str:
            with self.factory() as ws:
                t = prov.provision_employee(ws, employee_id=emp_id)
                return t.provisioning_status

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(_worker, range(4)))

        self.assertIn("ready", statuses)
        self.assertEqual(self.neon_harness.post_project_calls, 1)

    def test_13_single_flight_tenant_client_cache_and_schema_upgrade_from_0002(self) -> None:
        # Prepare a legacy v0002 tenant DB containing temporary memory row
        v2_path = (self.tmp_path / "tenant_v2.sqlite").as_posix()
        v2_uri = f"sqlite:///{v2_path}"
        v2_engine = create_db_engine(v2_uri)
        try:
            with v2_engine.begin() as conn:
                from backend.tenant_models import TenantPrivateConversationNote, TenantSchemaMigration
                TenantSchemaMigration.__table__.create(conn, checkfirst=True)
                TenantTemporaryMemory.__table__.create(conn, checkfirst=True)
                TenantPrivateConversationNote.__table__.create(conn, checkfirst=True)
                conn.execute(TenantSchemaMigration.__table__.insert().values(version="0001_tenant_initial"))
                conn.execute(TenantSchemaMigration.__table__.insert().values(version="0002_tenant_private_context"))
        finally:
            v2_engine.dispose()

        with self.factory() as s:
            emp = User(
                email="single.flight@warpdrive.test",
                password_hash=hash_password("SingleFlight123"),
                full_name="Single Flight",
                role="employee",
                is_active=True,
            )
            s.add(emp)
            s.flush()
            emp_id = emp.id
            s.add(
                EmployeeTenantDatabase(
                    employee_id=emp_id,
                    neon_project_id="proj-sf-1",
                    encrypted_connection_uri=encrypt_tenant_uri(v2_uri, encryption_key=self.enc_key, employee_id=emp_id),
                    schema_version="0002_tenant_private_context",
                    provisioning_status="ready",
                    access_status="active",
                )
            )
            s.commit()

        factory_calls = 0

        def _counting_mem_factory(raw_uri: str, _emp_id: str, _s: BackendSettings):
            nonlocal factory_calls
            factory_calls += 1
            time.sleep(0.05)
            store = self.mem_stores_by_uri.setdefault(raw_uri, _TrackableFakeMem0())
            return _TrackableMemoryService(store)

        settings = BackendSettings(
            database_url=self.db_url,
            jwt_secret="phase34_sf_jwt_secret_at_least_32chars!",
            memory_enabled=True,
            tenant_secret_encryption_key=self.enc_key,
        )
        mgr = TenantClientManager(settings=settings, tenant_memory_factory=_counting_mem_factory)
        try:
            def _resolve(_idx: int):
                with self.factory() as rs:
                    clients = mgr.resolve_for_employee(rs, employee_id=emp_id)
                    rs.commit()
                    return id(clients), clients.memory_service._store.closed

            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(_resolve, range(6)))

            # Single-flight guarantees only 1 initialization and NO caller receives a closed client
            self.assertEqual(factory_calls, 1)
            self.assertEqual(len({cid for cid, _ in results}), 1)
            self.assertTrue(all(not closed for _, closed in results))
            self.assertEqual(mgr.cached_count, 1)

            # Tenant DB automatically upgraded from 0002 to 0003_tenant_full_chat_history
            with self.factory() as s:
                reg = s.query(EmployeeTenantDatabase).filter_by(employee_id=emp_id).one()
                self.assertEqual(reg.schema_version, LATEST_TENANT_SCHEMA_VERSION)
                self.assertIn("tenant_conversations", set(inspect(mgr.resolve_for_employee(s, employee_id=emp_id).engine).get_table_names()))
        finally:
            mgr.close_all()

    def test_14_fail_closed_503_when_tenant_manager_missing_or_pending(self) -> None:
        client, llm = self._build_client(memory_enabled=False)
        self._seed_policy_doc()

        # Pending / unprovisioned user receives HTTP 503 on /api/chat/ask (no ephemeral 200 chat)
        with self.factory() as s:
            pending_emp = User(
                email="pending.failclosed@warpdrive.test",
                password_hash=hash_password("PendingPass123"),
                full_name="Pending FailClosed",
                role="employee",
                is_active=True,
            )
            s.add(pending_emp)
            s.flush()
            pending_id = pending_emp.id
            tenant_row = EmployeeTenantDatabase(
                employee_id=pending_id,
                provisioning_status="pending",
                access_status="active",
            )
            s.add(tenant_row)
            s.commit()

        emp_h = self._login(client, "pending.failclosed@warpdrive.test", "PendingPass123")
        llm.handler = lambda req: "Should not run. [SOURCES: 1]"
        r_pending = client.post("/api/chat/ask", headers=emp_h, json={"question": "Leave policy?"})
        self.assertEqual(r_pending.status_code, 503)
        self.assertEqual(len(llm.calls), 0)

        # Missing tenant_client_manager also fails closed with HTTP 503
        original_mgr = client.app.state.tenant_client_manager
        client.app.state.tenant_client_manager = None
        try:
            r_no_mgr = client.post("/api/chat/ask", headers=emp_h, json={"question": "Leave policy?"})
            self.assertEqual(r_no_mgr.status_code, 503)
            self.assertEqual(len(llm.calls), 0)
        finally:
            client.app.state.tenant_client_manager = original_mgr

        with self.factory() as s:
            self.assertEqual(s.query(UsageEvent).count(), 0)

    def test_15_retry_queue_does_not_starve_pending_jobs_behind_future_backoff(self) -> None:
        base_time = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)
        neon_client = NeonManagementClient(
            api_key="neon_api_secret_test_only",
            transport=httpx.MockTransport(self.neon_harness.handler),
        )
        prov = TenantProvisioningService(neon_client=neon_client, encryption_key=self.enc_key)

        failed_ids: list[uuid.UUID] = []
        with self.factory() as s:
            # Seed 3 older failed jobs whose next_retry_at is 30 minutes in the future (> limit=2 batch size)
            for idx in range(3):
                emp = User(
                    email=f"starve.fail.{idx}@warpdrive.test",
                    password_hash=hash_password("StarveStrong123"),
                    full_name=f"Starve Fail {idx}",
                    role="employee",
                    is_active=True,
                )
                s.add(emp)
                s.flush()
                tenant, job = prov.enqueue_for_employee(
                    s,
                    employee_id=emp.id,
                    now=base_time - timedelta(minutes=30 - idx),
                )
                tenant.provisioning_status = "failed"
                job.status = "failed"
                job.attempts = 1
                job.next_retry_at = base_time + timedelta(minutes=30)
                failed_ids.append(emp.id)

            # Seed 1 newer pending job created AFTER the 3 failed jobs
            pending_emp = User(
                email="starve.pending@warpdrive.test",
                password_hash=hash_password("StarveStrong123"),
                full_name="Starve Pending",
                role="employee",
                is_active=True,
            )
            s.add(pending_emp)
            s.flush()
            prov.enqueue_for_employee(s, employee_id=pending_emp.id, now=base_time - timedelta(seconds=5))
            pending_id = pending_emp.id
            s.commit()

        # Reconcile with limit=2 (smaller than 3 failed jobs!) -> must filter future failures in SQL and claim pending_emp!
        with self.factory() as s:
            stats = prov.reconcile_due_jobs(s, limit=2, force=False, now=base_time)
            self.assertEqual(stats["checked"], 1)
            self.assertEqual(stats["ready"], 1)
            self.assertEqual(stats["skipped"], 0)

            pending_reg = s.query(EmployeeTenantDatabase).filter_by(employee_id=pending_id).one()
            self.assertEqual(pending_reg.provisioning_status, "ready")
            for fid in failed_ids:
                f_reg = s.query(EmployeeTenantDatabase).filter_by(employee_id=fid).one()
                self.assertEqual(f_reg.provisioning_status, "failed")

    def test_16_nonblocking_invitation_accept_and_dispatcher_wakeup(self) -> None:
        client, _ = self._build_client(memory_enabled=False)
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        inv_res = client.post(
            "/api/auth/invitations",
            headers=admin_h,
            json={"email": "invitee.async@warpdrive.test"},
        )
        self.assertEqual(inv_res.status_code, 201, inv_res.text)
        invite_url = inv_res.json()["invitation_url"]
        raw_token = invite_url.split("token=")[-1]

        woke_calls: list[bool] = []

        class _WakeSpy:
            def wake(self) -> None:
                woke_calls.append(True)

        client.app.state.tenant_provisioning_dispatcher = _WakeSpy()
        acc = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "full_name": "Async Invitee",
                "password": "InviteeStrongPass123!",
            },
        )
        self.assertEqual(acc.status_code, 200, acc.text)
        self.assertTrue(acc.json()["activated"])
        self.assertEqual(acc.json()["tenant_provisioning_status"], "pending")
        self.assertEqual(self.neon_harness.post_project_calls, 0)
        self.assertEqual(len(woke_calls), 1)

        inv_h = self._login(client, "invitee.async@warpdrive.test", "InviteeStrongPass123!")
        self.assertEqual(
            client.post("/api/chat/ask", headers=inv_h, json={"question": "Any policy?"}).status_code,
            503,
        )

        # Asynchronous reconciliation completes provisioning so employee chat unlocks cleanly
        with self.factory() as s:
            stats = client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
            s.commit()
            self.assertEqual(stats["ready"], 1)
        self.assertEqual(self.neon_harness.post_project_calls, 1)

    def test_17_admin_lazy_tenant_iteration_20_tenants_cache_4_pagination_and_audit(self) -> None:
        client, llm = self._build_client(memory_enabled=False, max_cached=4)
        self._seed_policy_doc()
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")
        llm.handler = lambda req: "Planned leave requires 2 working days advance notice. [SOURCES: 1]"

        emp_records: list[tuple[uuid.UUID, str, str]] = []
        for idx in range(20):
            email = f"emp{idx:02d}.admin@warpdrive.test"
            ap = client.post("/api/admin/employees/approve", headers=admin_h, json={"email": email})
            self.assertEqual(ap.status_code, 201, ap.text)
            act = client.post(
                "/api/auth/employee/activate",
                json={
                    "email": email,
                    "activation_code": ap.json()["activation_code"],
                    "full_name": f"Employee {idx:02d}",
                    "password": "EmployeeStrongPass123!",
                },
            )
            self.assertEqual(act.status_code, 200, act.text)
            with self.factory() as s:
                client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
                s.commit()
            emp_id = uuid.UUID(act.json()["user"]["id"])
            emp_h = {"Authorization": f"Bearer {act.json()['access_token']}"}
            ask = client.post(
                "/api/chat/ask",
                headers=emp_h,
                json={"question": f"Secret question #{idx:02d}: What notice is needed for leave?"},
            )
            self.assertEqual(ask.status_code, 200, ask.text)
            msg_id = ask.json()["assistant_message_id"]
            conv_id = ask.json()["conversation_id"]
            if idx % 2 == 0:
                fb = client.post(
                    f"/api/chat/messages/{msg_id}/feedback",
                    headers=emp_h,
                    json={"rating": "helpful", "reason": f"Helpful feedback #{idx:02d}"},
                )
                self.assertEqual(fb.status_code, 201, fb.text)
            emp_records.append((emp_id, conv_id, msg_id))

        mgr: TenantClientManager = client.app.state.tenant_client_manager
        self.assertLessEqual(mgr.cached_count, 4)

        # Page 1 and Page 2 of global tenant pagination across 20 tenants under max_cached=4
        page1 = client.get("/api/admin/conversations?tenant_limit=10&tenant_offset=0&limit=50", headers=admin_h)
        self.assertEqual(page1.status_code, 200, page1.text)
        self.assertEqual(len(page1.json()["items"]), 10)
        self.assertEqual(page1.json()["total"], 10)
        self.assertLessEqual(mgr.cached_count, 4)

        page2 = client.get("/api/admin/conversations?tenant_limit=10&tenant_offset=10&limit=50", headers=admin_h)
        self.assertEqual(page2.status_code, 200, page2.text)
        self.assertEqual(len(page2.json()["items"]), 10)
        self.assertLessEqual(mgr.cached_count, 4)

        all_ids = {item["id"] for item in page1.json()["items"]} | {item["id"] for item in page2.json()["items"]}
        self.assertEqual(len(all_ids), 20)

        # Inspecting conversation on tenant #17 works past LRU cache=4 and records redacted AuditLog
        target_emp_id, target_conv_id, _ = emp_records[17]
        detail = client.get(f"/api/admin/conversations/{target_conv_id}", headers=admin_h)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(len(detail.json()["messages"]), 2)
        self.assertLessEqual(mgr.cached_count, 4)

        with self.factory() as s:
            view_audit = s.query(AuditLog).filter_by(action="admin.conversation_viewed").one()
            self.assertEqual(view_audit.target_id, target_conv_id)
            self.assertEqual(view_audit.metadata_json.get("employee_id"), str(target_emp_id))
            self.assertNotIn("Secret question", json.dumps(view_audit.metadata_json))

        # Admin feedback listing across all 20 tenants respects max_cached=4 and preserves API contract
        fb_res = client.get("/api/admin/feedback?tenant_limit=20&tenant_offset=0&limit=50", headers=admin_h)
        self.assertEqual(fb_res.status_code, 200, fb_res.text)
        self.assertEqual(fb_res.json()["total"], 10)
        self.assertLessEqual(mgr.cached_count, 4)

    def test_18_migration_0007_downgrade_nulls_only_tenant_only_usage_uuids(self) -> None:
        mig_db = self.tmp_path / "mig_downgrade.sqlite"
        mig_url = f"sqlite:///{mig_db.as_posix()}"
        cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", mig_url)
        alembic_command.upgrade(cfg, "head")

        mig_engine = create_db_engine(mig_url)
        try:
            mig_factory = create_session_factory(mig_engine)
            tenant_only_conv_id = uuid.uuid4()
            tenant_only_msg_id = uuid.uuid4()
            with mig_factory() as s:
                emp = User(
                    email="mig.emp@warpdrive.test",
                    password_hash=hash_password("MigStrong123!"),
                    full_name="Mig Emp",
                    role="employee",
                    is_active=True,
                )
                s.add(emp)
                s.flush()
                central_conv = Conversation(employee_id=emp.id, title="Central Legacy Conv")
                s.add(central_conv)
                s.flush()
                central_msg = Message(conversation_id=central_conv.id, role="assistant", content="Central answer")
                s.add(central_msg)
                s.flush()

                u_central = UsageEvent(
                    employee_id=emp.id,
                    conversation_id=central_conv.id,
                    message_id=central_msg.id,
                    provider="gemini",
                    model_name="gemini-3.5-flash-lite",
                    input_tokens=10,
                    output_tokens=10,
                    latency_ms=5,
                    status="success",
                    feedback_rating="helpful",
                )
                u_tenant = UsageEvent(
                    employee_id=emp.id,
                    conversation_id=tenant_only_conv_id,
                    message_id=tenant_only_msg_id,
                    provider="gemini",
                    model_name="gemini-3.5-flash-lite",
                    input_tokens=15,
                    output_tokens=20,
                    latency_ms=7,
                    status="success",
                    feedback_rating="unhelpful",
                )
                s.add_all([u_central, u_tenant])
                s.commit()
                u_central_id = u_central.id
                u_tenant_id = u_tenant.id
                central_conv_id = central_conv.id
                central_msg_id = central_msg.id
        finally:
            mig_engine.dispose()

        # Downgrade 20261216_0007 -> 20261216_0006 must succeed without FK IntegrityError
        alembic_command.downgrade(cfg, "20261216_0006")

        mig_engine2 = create_db_engine(mig_url)
        try:
            with create_session_factory(mig_engine2)() as s2:
                rows = {
                    row[0]: (row[1], row[2])
                    for row in s2.execute(
                        text("SELECT id, conversation_id, message_id FROM usage_events")
                    ).fetchall()
                }
                self.assertEqual(uuid.UUID(str(rows[u_central_id.hex if isinstance(list(rows.keys())[0], str) else u_central_id][0])), central_conv_id)
                tenant_row = rows[u_tenant_id.hex if isinstance(list(rows.keys())[0], str) else u_tenant_id]
                self.assertIsNone(tenant_row[0])
                self.assertIsNone(tenant_row[1])
                self.assertEqual(len(rows), 2)
        finally:
            mig_engine2.dispose()

        # Re-upgrade back to head cleanly
        alembic_command.upgrade(cfg, "head")

    def test_19_historical_chat_backfill_dry_run_execute_and_idempotent(self) -> None:
        client, _ = self._build_client(memory_enabled=False)
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")
        self._seed_policy_doc()

        def _provision(email: str, name: str) -> uuid.UUID:
            ap = client.post("/api/admin/employees/approve", headers=admin_h, json={"email": email})
            act = client.post(
                "/api/auth/employee/activate",
                json={
                    "email": email,
                    "activation_code": ap.json()["activation_code"],
                    "full_name": name,
                    "password": "BackfillStrongPass123!",
                },
            )
            self.assertEqual(act.status_code, 200)
            with self.factory() as s:
                client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
                s.commit()
            return uuid.UUID(act.json()["user"]["id"])

        alice_id = _provision("alice.backfill@warpdrive.test", "Alice Backfill")
        bob_id = _provision("bob.backfill@warpdrive.test", "Bob Backfill")

        t0 = datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc)
        t_del = datetime(2026, 12, 11, 12, 30, 0, tzinfo=timezone.utc)
        with self.factory() as s:
            doc = s.query(Document).one()
            chunk = s.query(DocumentChunk).first()

            alice_conv = Conversation(
                employee_id=alice_id,
                title="Alice Legacy Deleted Chat",
                created_at=t0,
                updated_at=t_del,
                deleted_at=t_del,
            )
            bob_conv = Conversation(
                employee_id=bob_id,
                title="Bob Legacy Active Chat",
                created_at=t0,
                updated_at=t0,
            )
            s.add_all([alice_conv, bob_conv])
            s.flush()

            alice_u = Message(conversation_id=alice_conv.id, role="user", content="Alice old Q?", created_at=t0)
            alice_a = Message(
                conversation_id=alice_conv.id,
                role="assistant",
                content="Alice old A [SOURCES: 1]",
                provider="gemini",
                model_name="gemini-3.5-flash-lite",
                latency_ms=42,
                token_usage={"has_evidence": True},
                created_at=t0 + timedelta(seconds=1),
            )
            bob_u = Message(conversation_id=bob_conv.id, role="user", content="Bob old Q?", created_at=t0)
            bob_a = Message(
                conversation_id=bob_conv.id,
                role="assistant",
                content="Bob old A [SOURCES: NONE]",
                provider="gemini",
                model_name="gemini-3.5-flash-lite",
                latency_ms=19,
                created_at=t0 + timedelta(seconds=1),
            )
            s.add_all([alice_u, alice_a, bob_u, bob_a])
            s.flush()

            alice_cit = MessageCitation(
                message_id=alice_a.id,
                document_id=doc.id,
                chunk_id=chunk.id if chunk else None,
                source_chunk_id=str(chunk.id) if chunk else "chunk-0",
                document_title_snapshot=doc.title,
                original_filename_snapshot=doc.original_filename,
                page_number=1,
                supporting_excerpt="Leave notice requires 2 working days.",
                relevance_score=0.91,
                citation_rank=0,
            )
            alice_fb = Feedback(
                message_id=alice_a.id,
                employee_id=alice_id,
                rating="helpful",
                reason="Exact policy link",
                created_at=t0 + timedelta(minutes=1),
                updated_at=t0 + timedelta(minutes=1),
            )
            alice_usage = UsageEvent(
                employee_id=alice_id,
                conversation_id=alice_conv.id,
                message_id=alice_a.id,
                provider="gemini",
                model_name="gemini-3.5-flash-lite",
                input_tokens=20,
                output_tokens=10,
                latency_ms=42,
                status="success",
                feedback_rating=None,
            )
            s.add_all([alice_cit, alice_fb, alice_usage])
            s.commit()
            alice_conv_id, bob_conv_id = alice_conv.id, bob_conv.id

        mgr: TenantClientManager = client.app.state.tenant_client_manager
        with self.factory() as s:
            # 1. Dry-run performs 0 writes into tenant DBs
            dry = backfill_historical_chat_to_tenants(s, tenant_manager=mgr, dry_run=True)
            self.assertEqual(dry.errors, [])
            self.assertEqual(dry.employees_scanned, 2)
            self.assertEqual(dry.conversations_inserted, 2)
            self.assertEqual(dry.messages_inserted, 4)
            self.assertEqual(dry.citations_inserted, 1)
            self.assertEqual(dry.feedback_inserted, 1)
            with mgr.lease_for_employee(s, employee_id=alice_id) as ta:
                with ta.session_factory() as ts:
                    self.assertEqual(ts.query(TenantConversation).count(), 0)

            # 2. Execute backfill -> each employee gets ONLY their own records with preserved state
            exe = backfill_historical_chat_to_tenants(s, tenant_manager=mgr, dry_run=False)
            self.assertEqual(exe.errors, [])
            self.assertEqual(exe.conversations_inserted, 2)
            self.assertEqual(exe.messages_inserted, 4)
            self.assertEqual(exe.citations_inserted, 1)
            self.assertEqual(exe.feedback_inserted, 1)
            self.assertEqual(exe.usage_ratings_synced, 1)

            with mgr.lease_for_employee(s, employee_id=alice_id) as ta:
                with ta.session_factory() as ts:
                    convs = ts.query(TenantConversation).all()
                    self.assertEqual([c.id for c in convs], [alice_conv_id])
                    self.assertIsNotNone(convs[0].deleted_at)
                    self.assertEqual(convs[0].title, "Alice Legacy Deleted Chat")
                    self.assertEqual(ts.query(TenantFeedback).one().reason, "Exact policy link")
                    self.assertEqual(ts.query(TenantMessageCitation).one().document_title_snapshot, "WarpDrive Leave Policy")
            with mgr.lease_for_employee(s, employee_id=bob_id) as tb:
                with tb.session_factory() as ts:
                    convs_b = ts.query(TenantConversation).all()
                    self.assertEqual([c.id for c in convs_b], [bob_conv_id])
                    self.assertIsNone(convs_b[0].deleted_at)
                    self.assertEqual(ts.query(TenantFeedback).count(), 0)

            # 3. Retry idempotency -> 0 inserts, 0 errors, no duplicates
            again = backfill_historical_chat_to_tenants(s, tenant_manager=mgr, dry_run=False)
            self.assertEqual(again.errors, [])
            self.assertEqual(again.conversations_inserted, 0)
            self.assertEqual(again.messages_inserted, 0)
            self.assertEqual(again.citations_inserted, 0)
            self.assertEqual(again.feedback_inserted, 0)
            self.assertEqual(again.conversations_already_present, 2)

        # CLI dry-run default exit check (uses temporary env DATABASE_URL)
        with patch.dict(
            "os.environ",
            {
                "DATABASE_URL": self.db_url,
                "TENANT_SECRET_ENCRYPTION_KEY": self.enc_key,
            },
            clear=False,
        ):
            self.assertEqual(backfill_main([]), 0)

    def test_20_concurrent_lease_prevents_premature_eviction_and_disposal(self) -> None:
        client, _ = self._build_client(memory_enabled=True, max_cached=2)
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        emp_ids: list[uuid.UUID] = []
        for idx in range(4):
            ap = client.post("/api/admin/employees/approve", headers=admin_h, json={"email": f"lease{idx}@warpdrive.test"})
            act = client.post(
                "/api/auth/employee/activate",
                json={
                    "email": f"lease{idx}@warpdrive.test",
                    "activation_code": ap.json()["activation_code"],
                    "full_name": f"Lease User {idx}",
                    "password": "LeaseStrongPass123!",
                },
            )
            self.assertEqual(act.status_code, 200)
            with self.factory() as s:
                client.app.state.tenant_provisioning_service.reconcile_due_jobs(s, force=True)
                s.commit()
            emp_ids.append(uuid.UUID(act.json()["user"]["id"]))

        mgr: TenantClientManager = client.app.state.tenant_client_manager
        with self.factory() as s:
            reg0 = s.query(EmployeeTenantDatabase).filter_by(employee_id=emp_ids[0]).one()
            uri0 = decrypt_tenant_uri(reg0.encrypted_connection_uri, encryption_key=self.enc_key, employee_id=emp_ids[0])

        acquired = threading.Event()
        release = threading.Event()
        worker_errors: list[BaseException] = []
        closed_before_release: list[bool] = []
        closed_inside_lease: list[bool] = []
        held_client_ref = []

        def _hold_lease() -> None:
            try:
                with self.factory() as ws:
                    with mgr.lease_for_employee(ws, employee_id=emp_ids[0]) as tenant0:
                        held_client_ref.append(tenant0)
                        acquired.set()
                        release.wait(timeout=5.0)
                        closed_inside_lease.append(tenant0.is_closed or self.mem_stores_by_uri[uri0].closed)
                        with tenant0.session_factory() as ts:
                            self.assertEqual(ts.execute(text("SELECT 1")).scalar_one(), 1)
            except BaseException as exc:
                worker_errors.append(exc)

        t = threading.Thread(target=_hold_lease)
        t.start()
        self.assertTrue(acquired.wait(timeout=3.0))

        # Trigger LRU pressure (max_cached=2) AND explicit eviction while emp_ids[0] lease is active
        with self.factory() as s:
            for other_id in emp_ids[1:]:
                with mgr.lease_for_employee(s, employee_id=other_id) as other_c:
                    with other_c.session_factory() as ts:
                        self.assertEqual(ts.execute(text("SELECT 1")).scalar_one(), 1)
            mgr.evict_tenant(emp_ids[0])
            closed_before_release.append(held_client_ref[0].is_closed or self.mem_stores_by_uri[uri0].closed)

        release.set()
        t.join(timeout=5.0)

        self.assertEqual(worker_errors, [])
        self.assertEqual(closed_before_release, [False])
        self.assertEqual(closed_inside_lease, [False])
        # Deferred retirement closes the resources as soon as the final active lease exits
        self.assertTrue(held_client_ref[0].is_closed)
        self.assertTrue(self.mem_stores_by_uri[uri0].closed)

    def test_21_backfill_dry_run_strictly_read_only_with_outdated_schema_and_encryption_key(self) -> None:
        client, _ = self._build_client(memory_enabled=False)
        outdated_db_path = self.tmp_path / "tenant_outdated_0002.sqlite"
        outdated_uri = f"sqlite:///{outdated_db_path.as_posix()}"
        outdated_eng = create_db_engine(outdated_uri)
        try:
            # Create tenant DB intentionally stopped at 0002 (missing 0003 chat tables)
            with outdated_eng.begin() as conn:
                TenantSchemaMigration.__table__.create(conn, checkfirst=True)
                TenantTemporaryMemory.__table__.create(conn, checkfirst=True)
                TenantPrivateConversationNote.__table__.create(conn, checkfirst=True)
                conn.execute(
                    TenantSchemaMigration.__table__.insert(),
                    [
                        {"version": "0001_tenant_initial"},
                        {"version": "0002_tenant_private_context"},
                    ],
                )
        finally:
            outdated_eng.dispose()

        missing_db_path = self.tmp_path / "missing_never_created.sqlite"
        missing_uri = f"sqlite:///{missing_db_path.as_posix()}"

        with self.factory() as s:
            emp_outdated = User(
                email="outdated.dry@warpdrive.test",
                password_hash=hash_password("DryStrong123!"),
                full_name="Outdated Tenant",
                role="employee",
                is_active=True,
            )
            emp_missing = User(
                email="missing.dry@warpdrive.test",
                password_hash=hash_password("DryStrong123!"),
                full_name="Missing Tenant",
                role="employee",
                is_active=True,
            )
            s.add_all([emp_outdated, emp_missing])
            s.flush()
            s.add_all(
                [
                    EmployeeTenantDatabase(
                        employee_id=emp_outdated.id,
                        neon_project_id="proj-outdated-dry",
                        provisioning_status="ready",
                        access_status="active",
                        schema_version="0002_tenant_private_context",
                        encrypted_connection_uri=encrypt_tenant_uri(
                            outdated_uri,
                            encryption_key=self.enc_key,
                            employee_id=emp_outdated.id,
                        ),
                    ),
                    EmployeeTenantDatabase(
                        employee_id=emp_missing.id,
                        neon_project_id="proj-missing-dry",
                        provisioning_status="ready",
                        access_status="active",
                        schema_version=LATEST_TENANT_SCHEMA_VERSION,
                        encrypted_connection_uri=encrypt_tenant_uri(
                            missing_uri,
                            encryption_key=self.enc_key,
                            employee_id=emp_missing.id,
                        ),
                    ),
                ]
            )
            conv_o = Conversation(employee_id=emp_outdated.id, title="Pre-cutover Chat")
            conv_m = Conversation(employee_id=emp_missing.id, title="Inaccessible Chat")
            s.add_all([conv_o, conv_m])
            s.flush()
            s.add_all(
                [
                    Message(conversation_id=conv_o.id, role="user", content="Should remain central on dry-run"),
                    Message(conversation_id=conv_m.id, role="user", content="Missing tenant DB check"),
                ]
            )
            s.commit()
            outdated_id = emp_outdated.id
            missing_id = emp_missing.id

        # 1. Dry-run with TenantClientManager AND TENANT_SECRET_ENCRYPTION_KEY configured
        mgr: TenantClientManager = client.app.state.tenant_client_manager
        with patch(
            "backend.tenant_router.apply_tenant_migrations",
            side_effect=AssertionError("apply_tenant_migrations must NEVER run in dry-run"),
        ), patch.object(
            mgr,
            "lease_for_employee",
            side_effect=AssertionError("lease_for_employee must NEVER run in dry-run"),
        ):
            # Target ONLY the outdated employee first
            with self.factory() as s:
                dry_o = backfill_historical_chat_to_tenants(
                    s,
                    tenant_manager=mgr,
                    dry_run=True,
                    employee_id=outdated_id,
                )
                self.assertEqual(dry_o.dry_run, True)
                self.assertEqual(dry_o.employees_scanned, 1)
                self.assertEqual(dry_o.employees_migrated, 0)
                self.assertEqual(dry_o.employees_skipped_outdated_schema, 1)
                self.assertEqual(dry_o.employees_skipped_inaccessible, 0)
                self.assertEqual(dry_o.conversations_inserted, 1)
                self.assertEqual(dry_o.messages_inserted, 1)
                self.assertEqual(dry_o.errors, [])
                self.assertTrue(any("outdated_schema" in w and "0002_tenant_private_context" in w for w in dry_o.warnings))

            # CLI dry-run with TENANT_SECRET_ENCRYPTION_KEY configured must NOT construct TenantClientManager
            with patch(
                "backend.backfill_tenant_chat.TenantClientManager",
                side_effect=AssertionError("TenantClientManager must NOT be constructed in dry-run CLI"),
            ), patch.dict(
                "os.environ",
                {
                    "DATABASE_URL": self.db_url,
                    "TENANT_SECRET_ENCRYPTION_KEY": self.enc_key,
                },
                clear=False,
            ):
                rc = backfill_main(["--employee-id", str(outdated_id)])
                self.assertEqual(rc, 0)

            # Inaccessible/missing tenant DB reports clear error without creating SQLite file on disk
            with self.factory() as s:
                dry_m = backfill_historical_chat_to_tenants(
                    s,
                    encryption_key=self.enc_key,
                    dry_run=True,
                    employee_id=missing_id,
                )
                self.assertEqual(dry_m.employees_skipped_inaccessible, 1)
                self.assertTrue(any("inaccessible" in e for e in dry_m.errors))
            self.assertFalse(missing_db_path.exists())

        # 2. Verify central DB state and outdated tenant DB schema are COMPLETELY UNCHANGED after dry-run
        with self.factory() as s:
            reg_o = s.query(EmployeeTenantDatabase).filter_by(employee_id=outdated_id).one()
            self.assertEqual(reg_o.schema_version, "0002_tenant_private_context")
            self.assertEqual(s.query(Conversation).count(), 2)
            self.assertEqual(s.query(Message).count(), 2)
            self.assertEqual(s.query(EmployeeTenantDatabase).count(), 2)
            self.assertEqual(s.query(UsageEvent).count(), 0)
            self.assertEqual(s.query(AuditLog).count(), 0)

        check_eng = create_db_engine(outdated_uri)
        try:
            with check_eng.connect() as conn:
                tables = set(inspect(conn).get_table_names())
                self.assertEqual(
                    tables,
                    {
                        "tenant_schema_migrations",
                        "tenant_temporary_memories",
                        "tenant_private_conversation_notes",
                    },
                )
                vers = [
                    r[0]
                    for r in conn.execute(
                        text("SELECT version FROM tenant_schema_migrations ORDER BY version ASC")
                    ).fetchall()
                ]
                self.assertEqual(vers, ["0001_tenant_initial", "0002_tenant_private_context"])
        finally:
            check_eng.dispose()

        # 3. Explicit --execute upgrades the outdated tenant safely and performs backfill
        with self.factory() as s:
            exe = backfill_historical_chat_to_tenants(
                s,
                tenant_manager=mgr,
                dry_run=False,
                employee_id=outdated_id,
            )
            self.assertEqual(exe.errors, [])
            self.assertEqual(exe.employees_migrated, 1)
            self.assertEqual(exe.conversations_inserted, 1)
            self.assertEqual(exe.messages_inserted, 1)
            reg_after = s.query(EmployeeTenantDatabase).filter_by(employee_id=outdated_id).one()
            self.assertEqual(reg_after.schema_version, LATEST_TENANT_SCHEMA_VERSION)


    def test_23_phase38_local_memory_two_employee_end_to_end_sandbox(self) -> None:
        """Exercise the real tenant router and memory APIs with two synthetic isolated tenants."""
        client, llm = self._build_client(memory_enabled=True, max_cached=4)
        admin_h = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        def _provision(email: str, full_name: str) -> tuple[uuid.UUID, dict[str, str]]:
            approved = client.post(
                "/api/admin/employees/approve",
                headers=admin_h,
                json={"email": email},
            )
            self.assertEqual(approved.status_code, 201, approved.text)
            activated = client.post(
                "/api/auth/employee/activate",
                json={
                    "email": email,
                    "activation_code": approved.json()["activation_code"],
                    "full_name": full_name,
                    "password": "SandboxEmployee123!",
                },
            )
            self.assertEqual(activated.status_code, 200, activated.text)
            with self.factory() as session:
                stats = client.app.state.tenant_provisioning_service.reconcile_due_jobs(session, force=True)
                session.commit()
            self.assertEqual(stats["ready"], 1)
            return (
                uuid.UUID(activated.json()["user"]["id"]),
                {"Authorization": f"Bearer {activated.json()['access_token']}"},
            )

        alice_id, alice_headers = _provision("alice.phase38@warpdrive.test", "Alice Phase38")
        bob_id, bob_headers = _provision("bob.phase38@warpdrive.test", "Bob Phase38")

        # Replace the legacy Mem0 test double with the real Phase 38 tenant-local service.
        old_manager = client.app.state.tenant_client_manager
        old_manager.close_all()
        manager = TenantClientManager(
            settings=client.app.state.settings,
            max_cached_clients=4,
        )
        self._mgrs.append(manager)
        client.app.state.tenant_client_manager = manager
        client.app.state.temporary_memory_service = TemporaryMemoryService(
            default_retention_days=30,
            default_top_k=5,
        )
        client.app.state.memory_classifier = MemoryClassifier(gemini_api_key=None)
        # Treat the in-process test double as external to exercise the privacy fail-closed path.
        llm.is_external = True

        # Create independent permanent and temporary records through the authenticated APIs.
        alice_create = client.post(
            "/api/memories",
            headers=alice_headers,
            json={"category": "permanent", "content": "Employee name is Alice Phase38"},
        )
        self.assertEqual(alice_create.status_code, 201, alice_create.text)
        alice_memory_id = alice_create.json()["id"]

        alice_task = client.post(
            "/api/memories",
            headers=alice_headers,
            json={
                "category": "temporary",
                "content": "Finish Phase 38 tenant sandbox validation",
                "memory_type": "task",
            },
        )
        self.assertEqual(alice_task.status_code, 201, alice_task.text)
        task_created_at = datetime.fromisoformat(alice_task.json()["created_at"])
        task_expires_at = datetime.fromisoformat(alice_task.json()["expires_at"])
        retention_seconds = (task_expires_at - task_created_at).total_seconds()
        self.assertGreaterEqual(retention_seconds, 30 * 24 * 60 * 60 - 1)
        self.assertLessEqual(retention_seconds, 30 * 24 * 60 * 60 + 1)

        bob_create = client.post(
            "/api/memories",
            headers=bob_headers,
            json={"category": "permanent", "content": "Employee name is Bob Phase38"},
        )
        self.assertEqual(bob_create.status_code, 201, bob_create.text)
        bob_memory_id = bob_create.json()["id"]

        # Authenticated list and update exercise the live route, not only the service class.
        alice_list = client.get("/api/memories?category=all", headers=alice_headers)
        self.assertEqual(alice_list.status_code, 200, alice_list.text)
        self.assertEqual(alice_list.json()["total"], 2)
        self.assertTrue(any("Alice Phase38" in item["content"] for item in alice_list.json()["memories"]))
        self.assertTrue(any("Finish Phase 38" in item["content"] for item in alice_list.json()["memories"]))

        alice_update = client.patch(
            f"/api/memories/{alice_memory_id}?category=permanent",
            headers=alice_headers,
            json={"content": "Employee name is Alice Phase38 Updated"},
        )
        self.assertEqual(alice_update.status_code, 200, alice_update.text)
        self.assertIn("Alice Phase38 Updated", alice_update.json()["content"])

        # Each account can only list and mutate its own database rows.
        bob_list = client.get("/api/memories?category=all", headers=bob_headers)
        self.assertEqual(bob_list.status_code, 200, bob_list.text)
        self.assertEqual(bob_list.json()["total"], 1)
        self.assertIn("Bob Phase38", bob_list.json()["memories"][0]["content"])
        self.assertNotIn(
            alice_memory_id,
            {item["id"] for item in bob_list.json()["memories"]},
        )
        self.assertEqual(
            client.delete(
                f"/api/memories/{alice_memory_id}?category=permanent",
                headers=bob_headers,
            ).status_code,
            404,
        )

        # Direct recall is answered from the correct tenant DB without calling the external LLM.
        with patch(
            "backend.rag_answer.VectorRetriever.retrieve",
            side_effect=AssertionError("Local personal-memory recall must not invoke embedding/vector retrieval."),
        ):
            alice_recall = client.post(
                "/api/chat/ask",
                headers=alice_headers,
                json={"question": "What is my name?"},
            )
            self.assertEqual(alice_recall.status_code, 200, alice_recall.text)
            self.assertIn("Alice Phase38 Updated", alice_recall.json()["answer"])
            self.assertEqual(alice_recall.json()["provider"], "local_employee_memory")
            self.assertEqual(llm.calls, [])

            bob_recall = client.post(
                "/api/chat/ask",
                headers=bob_headers,
                json={"question": "What is my name?"},
            )
            self.assertEqual(bob_recall.status_code, 200, bob_recall.text)
            self.assertIn("Bob Phase38", bob_recall.json()["answer"])
            self.assertNotIn("Alice Phase38", bob_recall.json()["answer"])
            self.assertEqual(llm.calls, [])

        # Delete and re-list verifies authenticated per-employee CRUD.
        bob_delete = client.delete(
            f"/api/memories/{bob_memory_id}?category=permanent",
            headers=bob_headers,
        )
        self.assertEqual(bob_delete.status_code, 200, bob_delete.text)
        self.assertTrue(bob_delete.json()["deleted"])
        self.assertEqual(
            client.get("/api/memories?category=permanent", headers=bob_headers).json()["total"],
            0,
        )

        # Verify separate tenant connection URIs, real table rows, and migration version 0004.
        with self.factory() as control_session:
            alice_tenant = manager.resolve_for_employee(control_session, employee_id=alice_id)
            bob_tenant = manager.resolve_for_employee(control_session, employee_id=bob_id)
            self.assertNotEqual(alice_tenant.uri_fingerprint, bob_tenant.uri_fingerprint)
            for tenant, expected_owner in (
                (alice_tenant, "Alice Phase38"),
                (bob_tenant, "Bob Phase38"),
            ):
                with tenant.session_factory() as tenant_session:
                    version_rows = tenant_session.execute(
                        text("SELECT version FROM tenant_schema_migrations ORDER BY version")
                    ).scalars().all()
                    self.assertIn("0004_tenant_local_permanent_memory", version_rows)
                    permanent_count = tenant_session.execute(
                        text("SELECT COUNT(*) FROM tenant_permanent_memories")
                    ).scalar_one()
                    if expected_owner == "Alice Phase38":
                        self.assertEqual(permanent_count, 1)
                        saved = tenant_session.execute(
                            text("SELECT memory_content FROM tenant_permanent_memories")
                        ).scalar_one()
                        self.assertIn("Alice Phase38 Updated", saved)
                    else:
                        self.assertEqual(permanent_count, 0)

        # Simulate a backend restart: evict all tenant clients, then read the same durable
        # records through a newly constructed manager and the authenticated HTTP API.
        manager.close_all()
        restarted_manager = TenantClientManager(
            settings=client.app.state.settings,
            max_cached_clients=4,
        )
        self._mgrs.append(restarted_manager)
        client.app.state.tenant_client_manager = restarted_manager

        alice_after_restart = client.get(
            "/api/memories?category=all",
            headers=alice_headers,
        )
        self.assertEqual(alice_after_restart.status_code, 200, alice_after_restart.text)
        self.assertEqual(alice_after_restart.json()["total"], 2)
        self.assertTrue(
            any("Alice Phase38 Updated" in item["content"] for item in alice_after_restart.json()["memories"])
        )
        bob_after_restart = client.get(
            "/api/memories?category=permanent",
            headers=bob_headers,
        )
        self.assertEqual(bob_after_restart.status_code, 200, bob_after_restart.text)
        self.assertEqual(bob_after_restart.json()["total"], 0)

        alice_recall_after_restart = client.post(
            "/api/chat/ask",
            headers=alice_headers,
            json={"question": "What is my name?"},
        )
        self.assertEqual(alice_recall_after_restart.status_code, 200, alice_recall_after_restart.text)
        self.assertIn("Alice Phase38 Updated", alice_recall_after_restart.json()["answer"])
        self.assertEqual(llm.calls, [])



    def test_24_chat_memory_cleanup_commits_before_permanent_memory_save(self) -> None:
        """Expired-memory cleanup must not hold a SQLite write lock during a second tenant session."""
        client, _llm = self._build_client(memory_enabled=True, max_cached=4)
        admin_headers = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        approval = client.post(
            "/api/admin/employees/approve",
            headers=admin_headers,
            json={"email": "memory.cleanup@warpdrive.test"},
        )
        self.assertEqual(approval.status_code, 201, approval.text)
        activated = client.post(
            "/api/auth/employee/activate",
            json={
                "email": "memory.cleanup@warpdrive.test",
                "activation_code": approval.json()["activation_code"],
                "full_name": "Memory Cleanup Test",
                "password": "MemoryCleanupStrong123!",
            },
        )
        self.assertEqual(activated.status_code, 200, activated.text)
        employee_id = uuid.UUID(activated.json()["user"]["id"])
        employee_headers = {"Authorization": f"Bearer {activated.json()['access_token']}"}

        with self.factory() as control_session:
            stats = client.app.state.tenant_provisioning_service.reconcile_due_jobs(
                control_session,
                force=True,
            )
            control_session.commit()
        self.assertEqual(stats["ready"], 1)

        old_manager = client.app.state.tenant_client_manager
        old_manager.close_all()
        manager = TenantClientManager(
            settings=client.app.state.settings,
            max_cached_clients=4,
        )
        self._mgrs.append(manager)
        client.app.state.tenant_client_manager = manager
        client.app.state.temporary_memory_service = TemporaryMemoryService(
            default_retention_days=30,
            default_top_k=5,
            cleanup_on_read=True,
        )
        client.app.state.memory_classifier = MemoryClassifier(gemini_api_key=None)

        with self.factory() as control_session:
            tenant = manager.resolve_for_employee(control_session, employee_id=employee_id)
        with tenant.session_factory() as tenant_session:
            tenant_session.add(
                TenantTemporaryMemory(
                    employee_id=employee_id,
                    memory_content="Expired synthetic task from a prior test.",
                    memory_type="task",
                    expires_at=datetime.now(timezone.utc) - timedelta(days=1),
                    status="active",
                )
            )
            tenant_session.commit()

        # No policy documents are configured for this isolated tenant, so RAG returns
        # its safe no-evidence response. The explicit first-person fact is still eligible
        # for deterministic local memory extraction after the cleanup transaction commits.
        response = client.post(
            "/api/chat/ask",
            headers=employee_headers,
            json={"question": "I work as a Technical Specialist."},
        )
        self.assertEqual(response.status_code, 200, response.text)

        permanent = client.get("/api/memories?category=permanent", headers=employee_headers)
        self.assertEqual(permanent.status_code, 200, permanent.text)
        self.assertTrue(
            any(
                "Technical Specialist" in item["content"]
                for item in permanent.json()["memories"]
            ),
            permanent.text,
        )
        with tenant.session_factory() as tenant_session:
            self.assertEqual(tenant_session.query(TenantTemporaryMemory).count(), 0)

    def test_25_memory_disabled_503_preserves_normal_chat_rag_history_and_rbac(self) -> None:
        """When MEMORY_ENABLED=false, /api/memories returns 503 while chat, RAG, history, and RBAC stay active."""
        from dataclasses import replace

        client, llm = self._build_client(memory_enabled=False, max_cached=4)
        client.app.state.settings = replace(client.app.state.settings, rag_min_similarity=0.0)
        llm.handler = (
            lambda req: (
                "Planned leave requires 2 working days notice. [SOURCES: 1]"
                if req.context_text
                else "Acknowledged. [SOURCES: NONE]"
            )
        )
        admin_headers = self._login(client, "admin.tenant@warpdrive.test", "AdminStrong123")

        def _provision(email: str, name: str) -> tuple[uuid.UUID, dict[str, str]]:
            ap = client.post("/api/admin/employees/approve", headers=admin_headers, json={"email": email})
            self.assertEqual(ap.status_code, 201, ap.text)
            act = client.post(
                "/api/auth/employee/activate",
                json={
                    "email": email,
                    "activation_code": ap.json()["activation_code"],
                    "full_name": name,
                    "password": "Phase50StrongPassword1!",
                },
            )
            self.assertEqual(act.status_code, 200, act.text)
            return uuid.UUID(act.json()["user"]["id"]), {"Authorization": f"Bearer {act.json()['access_token']}"}

        alice_id, alice_h = _provision("alice.p50@warpdrive.test", "Alice Phase50")
        _bob_id, bob_h = _provision("bob.p50@warpdrive.test", "Bob Phase50")
        with self.factory() as control_session:
            stats = client.app.state.tenant_provisioning_service.reconcile_due_jobs(
                control_session,
                force=True,
            )
            control_session.commit()
        self.assertEqual(stats["ready"], 2)

        for method, path, kwargs in [
            ("get", "/api/memories?category=all", {}),
            ("post", "/api/memories", {"json": {"category": "permanent", "content": "Role is Lead"}}),
            ("patch", f"/api/memories/{uuid.uuid4()}", {"json": {"content": "Updated"}}),
            ("delete", f"/api/memories/{uuid.uuid4()}", {}),
        ]:
            resp = getattr(client, method)(path, headers=alice_h, **kwargs)
            self.assertEqual(resp.status_code, 503, f"{method} {path}: {resp.text}")
            self.assertIn("temporarily disabled", resp.json()["detail"].lower())

        upload = client.post(
            "/api/admin/documents/upload",
            headers=admin_headers,
            data={"title": "Phase 50 Leave Policy"},
            files={
                "file": (
                    "leave.txt",
                    b"Planned leave requires 2 working days advance notice.",
                    "text/plain",
                )
            },
        )
        self.assertEqual(upload.status_code, 201, upload.text)

        ask = client.post(
            "/api/chat/ask",
            headers=alice_h,
            json={"question": "What notice is required for planned leave?"},
        )
        self.assertEqual(ask.status_code, 200, ask.text)
        self.assertTrue(ask.json()["grounded"])
        self.assertEqual(len(ask.json()["citations"]), 1)
        self.assertEqual(ask.json()["citations"][0]["document_title"], "Phase 50 Leave Policy")
        self.assertEqual(llm.calls[-1].memory_context, "")
        self.assertEqual(llm.calls[-1].temporary_memory_context, "")
        conv_id = ask.json()["conversation_id"]
        msg_id = ask.json()["assistant_message_id"]

        # Personal fact statement is neither persisted nor recalled while memory is disabled.
        client.post(
            "/api/chat/ask",
            headers=alice_h,
            json={"question": "My role is Staff Engineer."},
        )
        recall = client.post("/api/chat/ask", headers=alice_h, json={"question": "What is my role?"})
        self.assertEqual(recall.status_code, 200)
        self.assertNotIn("Staff Engineer", recall.json()["answer"])

        self.assertEqual(
            client.post(
                f"/api/chat/messages/{msg_id}/feedback",
                headers=alice_h,
                json={"rating": "helpful"},
            ).status_code,
            201,
        )
        self.assertEqual(client.get(f"/api/chat/conversations/{conv_id}", headers=bob_h).status_code, 404)
        self.assertEqual(client.get("/api/admin/overview", headers=alice_h).status_code, 403)
        self.assertEqual(client.get("/api/admin/overview", headers=admin_headers).status_code, 200)
        admin_convs = client.get("/api/admin/conversations", headers=admin_headers)
        self.assertEqual(admin_convs.status_code, 200)
        self.assertEqual(admin_convs.json()["tenant_total"], 2)
        with self.factory() as control_session:
            from backend.tenant_models import TenantPermanentMemory

            tenant = client.app.state.tenant_client_manager.resolve_for_employee(
                control_session, employee_id=alice_id
            )
            with tenant.session_factory() as ts:
                self.assertEqual(ts.query(TenantPermanentMemory).count(), 0)
                self.assertEqual(ts.query(TenantTemporaryMemory).count(), 0)


if __name__ == "__main__":
    unittest.main()
