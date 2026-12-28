"""Phase 24 backend API tests for Activation Codes, Employee Lifecycle, Overview, Analytics, and Settings."""

from __future__ import annotations

from datetime import timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import event, inspect, select

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app
from backend.config import BackendSettings
from backend.database import create_db_engine, create_session_factory
from backend.embeddings import DeterministicHashEmbeddingProvider
from backend.models import AuditLog, Conversation, Document, DocumentChunk, Feedback, Invitation, Message, UsageEvent, User, utcnow
from backend.security import hash_password
from tests.tenant_test_helpers import TEST_TENANT_ENCRYPTION_KEY, seed_test_tenant_databases


class _FakeTinyEngine:
    is_loaded = True

    def load(self) -> None:
        self.is_loaded = True

    def unload(self) -> None:
        self.is_loaded = False

    def status(self) -> dict[str, object]:
        return {
            "loaded": True,
            "tokenizer_type": "bpe",
            "vocab_size": 512,
            "checkpoint_step": 3000,
            "parameter_count": 940800,
        }


class TestPhase24BackendAPIs(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.db_url = f"sqlite:///{(self.tmp_path / 'phase24_api.sqlite').as_posix()}"

        cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")
        self.alembic_cfg = cfg

        engine = create_db_engine(self.db_url)
        factory = create_session_factory(engine)
        with factory() as s:
            admin = User(
                email="admin@warpdrive.test",
                password_hash=hash_password("AdminStrongPass123"),
                full_name="WarpDrive Admin",
                role="admin",
                is_active=True,
            )
            s.add(admin)
            s.commit()
            self.admin_id = admin.id
        seed_test_tenant_databases(factory, self.tmp_path)
        engine.dispose()

        self.settings = BackendSettings(
            database_url=self.db_url,
            jwt_secret="phase24-super-secret-jwt-key-32-plus-chars",
            document_storage_provider="local",
            local_document_storage_dir=str(self.tmp_path / "doc_store"),
            embedding_provider="deterministic",
            llm_provider="gemini",
            gemini_api_key="top-secret-gemini-api-key-never-leak",
            gemini_model="gemini-3.5-flash-lite",
            login_max_attempts=20,
            tenant_secret_encryption_key=TEST_TENANT_ENCRYPTION_KEY,
        )
        self.app = create_app(settings=self.settings, engine_factory=lambda _cfg: _FakeTinyEngine())
        self._client_cm = TestClient(self.app)
        self.client = self._client_cm.__enter__()

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)
        self._tmpdir.cleanup()

    def _login(self, email: str, password: str) -> str:
        r = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["access_token"]

    def test_01_alembic_0004_reversible_and_activation_lifecycle(self) -> None:
        # Check migration 0004 -> 0003 -> 0004
        alembic_command.downgrade(self.alembic_cfg, "20261202_0003")
        eng = create_db_engine(self.db_url)
        try:
            cols_before = {c["name"] for c in inspect(eng).get_columns("invitations")}
            self.assertNotIn("activation_code_hash", cols_before)
            alembic_command.upgrade(self.alembic_cfg, "head")
            cols_after = {c["name"] for c in inspect(eng).get_columns("invitations")}
            self.assertTrue({"activation_code_hash", "failed_attempts", "locked_at"}.issubset(cols_after))
        finally:
            eng.dispose()

        admin_tok = self._login("admin@warpdrive.test", "AdminStrongPass123")
        h_admin = {"Authorization": f"Bearer {admin_tok}"}

        # 1. Step-1 check-email on unapproved email returns not_approved
        r_unapproved = self.client.post(
            "/api/auth/employee/check-email",
            json={"email": "stranger@warpdrive.test"},
        )
        self.assertEqual(r_unapproved.status_code, 200)
        self.assertEqual(r_unapproved.json()["status"], "not_approved")

        # 2. Admin approves new employee -> gets one-time code; plaintext NOT in DB or audit logs
        r_app = self.client.post(
            "/api/admin/employees/approve",
            headers=h_admin,
            json={"email": "jane.doe@warpdrive.test"},
        )
        self.assertEqual(r_app.status_code, 201, r_app.text)
        code = r_app.json()["activation_code"]
        self.assertTrue(code.startswith("WD-"))
        inv_id = r_app.json()["employee"]["invitation_id"]

        # Duplicate active approval rejected cleanly (409)
        self.assertEqual(
            self.client.post(
                "/api/admin/employees/approve",
                headers=h_admin,
                json={"email": "jane.doe@warpdrive.test"},
            ).status_code,
            409,
        )

        with self.app.state.db_session_factory() as s:
            inv = s.scalar(select(Invitation).where(Invitation.id == uuid.UUID(inv_id)))
            assert inv is not None
            self.assertNotEqual(inv.activation_code_hash, code)
            audits = s.scalars(select(AuditLog)).all()
            self.assertTrue(all(code not in str(a.metadata_json) for a in audits))

        # 3. Check-email now reports pending_activation
        r_chk = self.client.post(
            "/api/auth/employee/check-email",
            json={"email": "jane.doe@warpdrive.test"},
        )
        self.assertEqual(r_chk.status_code, 200)
        self.assertEqual(r_chk.json()["status"], "pending_activation")

        # 4. Wrong code rejected; valid code (even lowercase/no dashes) activates and logs in
        r_bad_code = self.client.post(
            "/api/auth/employee/activate",
            json={
                "email": "jane.doe@warpdrive.test",
                "activation_code": "WD-WRONG-CODE",
                "full_name": "Jane Doe",
                "password": "StrongEmployeePass123",
            },
        )
        self.assertEqual(r_bad_code.status_code, 400)

        normalized_input = code.replace("-", "").lower()
        r_act = self.client.post(
            "/api/auth/employee/activate",
            json={
                "email": "jane.doe@warpdrive.test",
                "activation_code": normalized_input,
                "full_name": "Jane Doe",
                "password": "StrongEmployeePass123",
            },
        )
        self.assertEqual(r_act.status_code, 200, r_act.text)
        emp_token = r_act.json()["access_token"]
        emp_id = r_act.json()["user"]["id"]
        h_emp = {"Authorization": f"Bearer {emp_token}"}

        # Check-email now reports activated; cannot re-activate
        self.assertEqual(
            self.client.post("/api/auth/employee/check-email", json={"email": "jane.doe@warpdrive.test"}).json()["status"],
            "activated",
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/employee/activate",
                json={
                    "email": "jane.doe@warpdrive.test",
                    "activation_code": code,
                    "full_name": "Jane Clone",
                    "password": "StrongEmployeePass123",
                },
            ).status_code,
            409,
        )

        # 5. Suspend active employee -> immediately invalidates JWT on subsequent protected requests
        r_susp = self.client.post(f"/api/admin/employees/{emp_id}/suspend", headers=h_admin)
        self.assertEqual(r_susp.status_code, 200)
        self.assertEqual(r_susp.json()["status"], "suspended")
        self.assertEqual(self.client.get("/api/chat/conversations", headers=h_emp).status_code, 401)
        self.assertEqual(
            self.client.post("/api/auth/employee/check-email", json={"email": "jane.doe@warpdrive.test"}).json()["status"],
            "suspended",
        )

        # Reactivate -> login works cleanly again
        r_react = self.client.post(f"/api/admin/employees/{emp_id}/reactivate", headers=h_admin)
        self.assertEqual(r_react.status_code, 200)
        self.assertEqual(r_react.json()["status"], "active")
        self._login("jane.doe@warpdrive.test", "StrongEmployeePass123")

    def test_02_code_lockout_revocation_rbac_overview_analytics_and_safe_settings(self) -> None:
        admin_tok = self._login("admin@warpdrive.test", "AdminStrongPass123")
        h_admin = {"Authorization": f"Bearer {admin_tok}"}

        # 5 invalid activation attempts lock the code
        r_app1 = self.client.post(
            "/api/admin/employees/approve",
            headers=h_admin,
            json={"email": "locked.emp@warpdrive.test"},
        )
        self.assertEqual(r_app1.status_code, 201)
        for idx in range(5):
            r_try = self.client.post(
                "/api/auth/employee/activate",
                json={
                    "email": "locked.emp@warpdrive.test",
                    "activation_code": f"WD-BAD{idx}-XXXX",
                    "full_name": "Locked Emp",
                    "password": "StrongPassword123",
                },
            )
            self.assertEqual(r_try.status_code, 429 if idx == 4 else 400)

        # Pending approval revocation flow
        r_app2 = self.client.post(
            "/api/admin/employees/approve",
            headers=h_admin,
            json={"email": "revoked.emp@warpdrive.test"},
        )
        self.assertEqual(r_app2.status_code, 201)
        inv2_id = r_app2.json()["employee"]["invitation_id"]
        code2 = r_app2.json()["activation_code"]
        r_rev = self.client.post(f"/api/admin/employees/invitations/{inv2_id}/revoke", headers=h_admin)
        self.assertEqual(r_rev.status_code, 200)
        self.assertEqual(r_rev.json()["status"], "revoked")
        self.assertEqual(
            self.client.post(
                "/api/auth/employee/activate",
                json={
                    "email": "revoked.emp@warpdrive.test",
                    "activation_code": code2,
                    "full_name": "Revoked Emp",
                    "password": "StrongPassword123",
                },
            ).status_code,
            400,
        )

        # Seed active employee, document, conversation, messages, feedback, usage event to test analytics & RBAC
        with self.app.state.db_session_factory() as s:
            emp = User(
                email="real.emp@warpdrive.test",
                password_hash=hash_password("RealEmployee123"),
                full_name="Real Employee",
                role="employee",
                is_active=True,
            )
            s.add(emp)
            s.flush()

            doc = Document(
                title="Travel Policy",
                original_filename="travel.pdf",
                storage_key="documents/travel.pdf",
                file_type="pdf",
                file_size=1024,
                checksum="f" * 64,
                status="indexed",
                uploaded_by=self.admin_id,
            )
            s.add(doc)
            s.flush()

            conv = Conversation(employee_id=emp.id, title="Travel Q")
            s.add(conv)
            s.flush()
            umsg = Message(conversation_id=conv.id, role="user", content="Meal cap?")
            amsg = Message(
                conversation_id=conv.id,
                role="assistant",
                content="$45 per day",
                provider="gemini",
                model_name="gemini-3.5-flash-lite",
                latency_ms=320,
            )
            s.add_all([umsg, amsg])
            s.flush()
            s.add(Feedback(message_id=amsg.id, employee_id=emp.id, rating="helpful", reason="Exact"))
            s.add(
                UsageEvent(
                    employee_id=emp.id,
                    conversation_id=conv.id,
                    message_id=amsg.id,
                    provider="gemini",
                    model_name="gemini-3.5-flash-lite",
                    input_tokens=150,
                    output_tokens=20,
                    latency_ms=320,
                    status="success",
                    feedback_rating="helpful",
                )
            )
            s.commit()

        emp_tok = self._login("real.emp@warpdrive.test", "RealEmployee123")
        h_emp = {"Authorization": f"Bearer {emp_tok}"}

        # Non-admin employee denied on all Admin Phase 24 endpoints
        for route in ("/api/admin/employees", "/api/admin/overview", "/api/admin/analytics", "/api/admin/settings"):
            self.assertEqual(self.client.get(route, headers=h_emp).status_code, 403)

        # Admin Overview verification
        r_ov = self.client.get("/api/admin/overview", headers=h_admin)
        self.assertEqual(r_ov.status_code, 200)
        ov = r_ov.json()
        self.assertEqual(ov["active_employees"], 1)
        self.assertEqual(ov["indexed_documents"], 1)
        self.assertEqual(ov["total_questions"], 1)
        self.assertEqual(ov["helpful_feedback_count"], 1)

        # Admin Analytics verification
        r_an = self.client.get("/api/admin/analytics", headers=h_admin)
        self.assertEqual(r_an.status_code, 200)
        an = r_an.json()
        self.assertEqual(len(an["questions_per_day"]), 1)
        self.assertEqual(an["questions_per_day"][0]["questions"], 1)
        self.assertEqual(an["feedback_summary"]["helpful"], 1)
        self.assertEqual(an["provider_usage"][0]["provider"], "gemini")
        self.assertEqual(an["document_summary"]["by_file_type"]["pdf"], 1)

        # Admin Settings verification: NEVER exposes secret values
        r_set = self.client.get("/api/admin/settings", headers=h_admin)
        self.assertEqual(r_set.status_code, 200)
        raw_txt = r_set.text
        self.assertNotIn("top-secret-gemini-api-key-never-leak", raw_txt)
        self.assertNotIn("phase24-super-secret-jwt-key", raw_txt)
        self.assertTrue(r_set.json()["gemini_configured"])

    def test_03_analytics_uses_grouped_sql_and_preserves_30_day_response(self) -> None:
        admin_tok = self._login("admin@warpdrive.test", "AdminStrongPass123")
        h_admin = {"Authorization": f"Bearer {admin_tok}"}
        now = utcnow()

        with self.app.state.db_session_factory() as s:
            emp = User(
                email="analytics.emp@warpdrive.test",
                password_hash=hash_password("AnalyticsEmployee123"),
                full_name="Analytics Employee",
                role="employee",
                is_active=True,
            )
            s.add(emp)
            s.flush()

            conv = Conversation(employee_id=emp.id, title="Analytics load test")
            s.add(conv)
            s.flush()
            msg = Message(
                conversation_id=conv.id,
                role="assistant",
                content="Synthetic analytics event",
                provider="gemini",
                model_name="gemini-test",
                latency_ms=100,
            )
            s.add(msg)
            s.flush()

            statuses = ("success", "no_evidence", "error")
            ratings = ("helpful", "unhelpful")
            for offset in range(36):
                s.add(
                    UsageEvent(
                        employee_id=emp.id,
                        conversation_id=conv.id,
                        message_id=msg.id,
                        provider="gemini",
                        model_name="gemini-test",
                        input_tokens=offset + 1,
                        output_tokens=10,
                        latency_ms=100 + offset,
                        status=statuses[offset % len(statuses)],
                        feedback_rating=ratings[offset % len(ratings)],
                        created_at=now - timedelta(days=offset),
                    )
                )

            for file_type, status_value, checksum in (
                ("pdf", "indexed", "a" * 64),
                ("docx", "failed", "b" * 64),
                ("pdf", "uploaded", "c" * 64),
                ("txt", "deleted", "d" * 64),
            ):
                s.add(
                    Document(
                        title=f"Synthetic {file_type} {status_value}",
                        original_filename=f"{status_value}.{file_type}",
                        storage_key=f"documents/{checksum}",
                        file_type=file_type,
                        file_size=128,
                        checksum=checksum,
                        status=status_value,
                        uploaded_by=self.admin_id,
                    )
                )
            s.commit()

        statements: list[str] = []

        def capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
            statements.append(statement.lower().replace('"', ""))

        engine = self.app.state.db_engine
        event.listen(engine, "before_cursor_execute", capture_sql)
        try:
            response = self.client.get("/api/admin/analytics", headers=h_admin)
        finally:
            event.remove(engine, "before_cursor_execute", capture_sql)

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()

        daily = payload["questions_per_day"]
        self.assertEqual(len(daily), 30)
        self.assertEqual(
            [point["date"] for point in daily],
            sorted(point["date"] for point in daily),
        )
        self.assertEqual(
            daily[0]["date"],
            (now.date() - timedelta(days=29)).isoformat(),
        )
        self.assertTrue(all(point["questions"] == 1 for point in daily))
        self.assertEqual(daily[-1]["questions"], 1)

        self.assertEqual(payload["feedback_summary"], {
            "helpful": 18,
            "unhelpful": 18,
            "total": 36,
        })
        provider = payload["provider_usage"][0]
        self.assertEqual(provider["provider"], "gemini")
        self.assertEqual(provider["model_name"], "gemini-test")
        self.assertEqual(provider["requests"], 36)
        self.assertEqual(provider["success_count"], 12)
        self.assertEqual(provider["no_evidence_count"], 12)
        self.assertEqual(provider["error_count"], 12)
        self.assertEqual(provider["avg_latency_ms"], 117.5)
        self.assertEqual(provider["total_input_tokens"], 666)
        self.assertEqual(provider["total_output_tokens"], 360)

        documents = payload["document_summary"]
        self.assertEqual(documents["indexed"], 1)
        self.assertEqual(documents["failed"], 1)
        self.assertEqual(documents["uploaded"], 1)
        self.assertEqual(documents["deleted"], 1)
        self.assertEqual(documents["by_file_type"], {"pdf": 2, "docx": 1, "txt": 0})

        usage_queries = [sql for sql in statements if "from usage_events" in sql]
        document_queries = [sql for sql in statements if "from documents" in sql]
        self.assertTrue(any("group by" in sql for sql in usage_queries))
        self.assertTrue(any("group by" in sql for sql in document_queries))
        self.assertFalse(
            any("select usage_events.id as usage_events_id" in sql for sql in usage_queries),
            "Analytics must not materialize complete UsageEvent ORM rows.",
        )
        self.assertFalse(
            any("select documents.id as documents_id" in sql for sql in document_queries),
            "Analytics must not materialize complete Document ORM rows.",
        )

    def test_04_employee_summary_uses_sql_counts_and_preserves_invitation_filters(self) -> None:
        admin_tok = self._login("admin@warpdrive.test", "AdminStrongPass123")
        h_admin = {"Authorization": f"Bearer {admin_tok}"}
        now = utcnow()

        with self.app.state.db_session_factory() as s:
            active_emp = User(
                email="registered@warpdrive.test",
                password_hash=hash_password("RegisteredEmployee123"),
                full_name="Registered Employee",
                role="employee",
                is_active=True,
            )
            suspended_emp = User(
                email="suspended@warpdrive.test",
                password_hash=hash_password("SuspendedEmployee123"),
                full_name="Suspended Employee",
                role="employee",
                is_active=False,
            )
            s.add_all([active_emp, suspended_emp])
            s.flush()

            invitation_cases = (
                ("Pending@warpdrive.test", now + timedelta(days=2), None, None, 0, None),
                ("pending@warpdrive.test", now + timedelta(days=3), None, None, 0, None),
                ("registered@warpdrive.test", now + timedelta(days=2), None, None, 0, None),
                ("expired@warpdrive.test", now - timedelta(days=1), None, None, 0, None),
                ("revoked@warpdrive.test", now + timedelta(days=2), None, now, 0, None),
                ("locked@warpdrive.test", now + timedelta(days=2), None, None, 0, now),
                ("failed@warpdrive.test", now + timedelta(days=2), None, None, 5, None),
                ("accepted@warpdrive.test", now + timedelta(days=2), now, None, 0, None),
            )
            for index, (email, expires_at, accepted_at, revoked_at, failed_attempts, locked_at) in enumerate(
                invitation_cases,
                start=1,
            ):
                s.add(
                    Invitation(
                        email=email,
                        token_hash=f"{index:064x}",
                        invited_by=self.admin_id,
                        expires_at=expires_at,
                        accepted_at=accepted_at,
                        revoked_at=revoked_at,
                        failed_attempts=failed_attempts,
                        locked_at=locked_at,
                    )
                )
            s.commit()

        statements: list[str] = []

        def capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
            statements.append(statement.lower().replace('"', ""))

        engine = self.app.state.db_engine
        event.listen(engine, "before_cursor_execute", capture_sql)
        try:
            response = self.client.get("/api/admin/overview", headers=h_admin)
        finally:
            event.remove(engine, "before_cursor_execute", capture_sql)

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["active_employees"], 1)
        self.assertEqual(payload["suspended_employees"], 1)
        self.assertEqual(payload["pending_activation_employees"], 1)
        self.assertEqual(payload["total_employees"], 3)

        user_aggregate_queries = [
            sql for sql in statements if "from users" in sql and "group by" in sql
        ]
        invitation_aggregate_queries = [
            sql for sql in statements if "from invitations" in sql and "count(" in sql
        ]
        self.assertTrue(any("users.is_active" in sql for sql in user_aggregate_queries))
        self.assertTrue(any("not (exists" in sql or "not exists" in sql for sql in invitation_aggregate_queries))
        self.assertTrue(any("count(distinct" in sql for sql in invitation_aggregate_queries))
        self.assertFalse(
            any("select users.email" in sql for sql in user_aggregate_queries),
            "Employee summary must not fetch employee email values into Python.",
        )
        self.assertFalse(
            any("select invitations.id as invitations_id" in sql for sql in invitation_aggregate_queries),
            "Employee summary must not materialize Invitation ORM rows.",
        )



if __name__ == "__main__":
    unittest.main()
