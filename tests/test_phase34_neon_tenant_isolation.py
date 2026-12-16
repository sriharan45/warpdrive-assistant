"""Phase 34 tests for physical Neon database-per-employee provisioning, encryption, lifecycle & routing."""

from __future__ import annotations

from datetime import datetime, timezone
import json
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
from backend.memory_classifier import MemoryClassifier
from backend.memory_service import Mem0EmployeeMemoryService
from backend.models import (
    Document,
    DocumentChunk,
    EmployeeTenantDatabase,
    TenantProvisioningJob,
    User,
)
from backend.neon_client import NeonManagementClient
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
from backend.tenant_models import TenantTemporaryMemory
from backend.tenant_provisioning_service import TenantProvisioningService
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
    provider_name = "gemini"
    model_name = "gemini-3.5-flash-lite"
    is_external = True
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
            is_external=True,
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

    def _build_client(self, *, memory_enabled: bool = True, max_cached: int = 16) -> tuple[TestClient, _TenantMockLLM]:
        uploads = self.tmp_path / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        settings = BackendSettings(
            database_url=self.db_url,
            jwt_secret="phase34_neon_jwt_secret_at_least_32chars!",
            cookie_secure=False,
            embedding_provider="deterministic",
            llm_provider="gemini",
            gemini_api_key="test-key",
            local_document_storage_dir=str(uploads),
            rag_min_similarity=0.0,
            memory_enabled=memory_enabled,
            neon_api_key="neon_api_secret_test_only",
            tenant_secret_encryption_key=self.enc_key,
            tenant_pool_max_cached_clients=max_cached,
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

        # Completing activation (password setup) provisions ONE dedicated Neon project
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
        self.assertEqual(self.neon_harness.post_project_calls, 1)

        with self.factory() as s:
            reg = s.query(EmployeeTenantDatabase).one()
            self.assertEqual(reg.provisioning_status, "ready")
            self.assertEqual(reg.access_status, "active")
            self.assertEqual(reg.schema_version, LATEST_TENANT_SCHEMA_VERSION)
            self.assertIsNotNone(reg.encrypted_connection_uri)
            self.assertNotIn("sqlite:///", reg.encrypted_connection_uri)
            job = s.query(TenantProvisioningJob).one()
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

        # Simulate transient Neon API 503 during activation
        self.neon_harness.fail_next_post = True
        act = client.post(
            "/api/auth/employee/activate",
            json={
                "email": "bob.retry@warpdrive.test",
                "activation_code": code,
                "full_name": "Bob Retry",
                "password": "BobStrongPass123",
            },
        )
        # Activation succeeds durably even when Neon API transiently fails!
        self.assertEqual(act.status_code, 200, act.text)
        bob_h = {"Authorization": f"Bearer {act.json()['access_token']}"}
        bob_id = uuid.UUID(act.json()["user"]["id"])

        with self.factory() as s:
            reg = s.query(EmployeeTenantDatabase).filter_by(employee_id=bob_id).one()
            self.assertEqual(reg.provisioning_status, "failed")
            self.assertIsNotNone(reg.last_error)
            self.assertNotIn("neon_api_secret_test_only", reg.last_error or "")
            job = s.query(TenantProvisioningJob).filter_by(employee_id=bob_id).one()
            self.assertEqual(job.status, "failed")
            self.assertIsNotNone(job.next_retry_at)

        # Shared company-policy RAG MUST keep working while tenant DB failed
        llm.handler = lambda req: "Leave requires 2 working days notice and manager approval. [SOURCES: 1]"
        rag_res = client.post(
            "/api/chat/ask",
            headers=bob_h,
            json={"question": "What notice is needed for leave?"},
        )
        self.assertEqual(rag_res.status_code, 200)
        self.assertTrue(rag_res.json()["grounded"])
        self.assertEqual(len(rag_res.json()["citations"]), 1)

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
        self.assertIn("Alice Iso", restarted_llm.calls[-1].memory_context)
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


if __name__ == "__main__":
    unittest.main()
