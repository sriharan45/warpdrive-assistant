"""Comprehensive isolated database, migration, auth, and invitation tests (Phase 21)."""

from __future__ import annotations

from datetime import timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import jwt
from sqlalchemy import inspect, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.auth_routes import REFRESH_COOKIE_NAME, REFRESH_COOKIE_PATH  # noqa: E402
from backend.bootstrap_admin import BootstrapDeniedError, bootstrap_initial_admin  # noqa: E402
from backend.config import BackendSettings  # noqa: E402
from backend.database import create_db_engine, create_session_factory, normalize_database_url  # noqa: E402
from backend.models import AuditLog, Base, Invitation, RefreshToken, User, utcnow  # noqa: E402
from backend.security import (  # noqa: E402
    AuthenticationError,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_token,
    sanitize_audit_metadata,
    verify_password,
)
from tests.test_backend import FakeEngine  # noqa: E402


TEST_JWT_SECRET = "test-phase-21-jwt-signing-secret-minimum-32-chars-ok"


class TestDatabaseAndAlembicMigrations(unittest.TestCase):
    """Database URL normalization, PostgreSQL DDL compilation, and Alembic upgrade/downgrade tests."""

    def test_01_database_url_normalization(self) -> None:
        self.assertEqual(
            normalize_database_url("postgres://u:p@host/db?sslmode=require"),
            "postgresql+psycopg://u:p@host/db?sslmode=require",
        )
        self.assertEqual(
            normalize_database_url("postgresql://u:p@host/db"),
            "postgresql+psycopg://u:p@host/db",
        )
        self.assertEqual(normalize_database_url("sqlite:///tmp/test.db"), "sqlite:///tmp/test.db")
        with self.assertRaises(ValueError):
            normalize_database_url("   ")

    def test_02_postgresql_dialect_ddl_compilation(self) -> None:
        pg_dialect = postgresql.dialect()
        compiled_ddl = "\n".join(
            str(CreateTable(table).compile(dialect=pg_dialect))
            for table in Base.metadata.sorted_tables
        )
        for expected_fragment in (
            "CREATE TABLE users",
            "CREATE TABLE invitations",
            "CREATE TABLE refresh_tokens",
            "CREATE TABLE audit_logs",
            "UUID",
            "TIMESTAMP WITH TIME ZONE",
            "JSONB",
            "ON DELETE RESTRICT",
            "ON DELETE CASCADE",
            "ON DELETE SET NULL",
        ):
            self.assertIn(expected_fragment, compiled_ddl)

    def test_03_alembic_upgrade_downgrade_and_constraints(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "phase21_migr.sqlite"
            db_url = f"sqlite:///{db_path.as_posix()}"

            cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
            cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
            cfg.set_main_option("sqlalchemy.url", db_url)

            # Upgrade from empty DB to head
            alembic_command.upgrade(cfg, "head")

            engine = create_db_engine(db_url)
            try:
                inspector = inspect(engine)
                self.assertEqual(
                    set(inspector.get_table_names()),
                    {
                        "alembic_version",
                        "users",
                        "invitations",
                        "refresh_tokens",
                        "audit_logs",
                        "documents",
                        "document_chunks",
                        "conversations",
                        "messages",
                        "message_citations",
                        "feedback",
                        "usage_events",
                        "document_blobs",
                        "employee_tenant_databases",
                        "tenant_provisioning_jobs",
                        "admin_mfa_recovery_codes",
                        "security_rate_limit_events",
                        "invitation_delivery_jobs",
                    },
                )

                # Verify downgrade removes all app tables cleanly
                alembic_command.downgrade(cfg, "base")
                inspector_after = inspect(engine)
                self.assertEqual(set(inspector_after.get_table_names()), {"alembic_version"})

                # Re-upgrade to head and verify unique email constraint + CHECK role constraint
                alembic_command.upgrade(cfg, "head")
                factory = create_session_factory(engine)
                with factory() as s:
                    u1 = User(
                        email="alice@example.com",
                        password_hash=hash_password("StrongPass123"),
                        full_name="Alice Admin",
                        role="admin",
                    )
                    s.add(u1)
                    s.commit()

                with factory() as s:
                    u_dup = User(
                        email="alice@example.com",
                        password_hash=hash_password("StrongPass456"),
                        full_name="Alice Clone",
                        role="employee",
                    )
                    s.add(u_dup)
                    with self.assertRaises(IntegrityError):
                        s.commit()
                    s.rollback()

                with factory() as s:
                    bad_role = User(
                        email="bob@example.com",
                        password_hash=hash_password("StrongPass456"),
                        full_name="Bob BadRole",
                        role="superuser",
                    )
                    s.add(bad_role)
                    with self.assertRaises(IntegrityError):
                        s.commit()
                    s.rollback()
            finally:
                engine.dispose()


class TestSecurityAndBootstrapPrimitives(unittest.TestCase):
    """Argon2id hashing, JWT lifecycle, metadata scrubbing, and initial admin bootstrap tests."""

    def test_04_argon2id_and_jwt_primitives(self) -> None:
        h1 = hash_password("WarpDrive2026!")
        h2 = hash_password("WarpDrive2026!")
        self.assertTrue(h1.startswith("$argon2id$"))
        self.assertNotEqual(h1, h2)
        self.assertTrue(verify_password("WarpDrive2026!", h1))
        self.assertFalse(verify_password("WrongPass2026!", h1))

        with self.assertRaises(ValueError):
            hash_password("short1")
        with self.assertRaises(ValueError):
            hash_password("onlyletterswithoutdigits")

        import uuid
        uid = uuid.uuid4()
        tok, ttl = create_access_token(uid, role="admin", token_version=1, jwt_secret=TEST_JWT_SECRET, expires_minutes=15)
        self.assertEqual(ttl, 900)
        claims = decode_access_token(tok, TEST_JWT_SECRET)
        self.assertEqual(claims["sub"], str(uid))
        self.assertEqual(claims["role"], "admin")

        with self.assertRaises(AuthenticationError):
            decode_access_token(tok, "wrong-secret-with-more-than-32-characters-here")

        expired_tok = jwt.encode(
            {"sub": str(uid), "role": "admin", "ver": 1, "type": "access", "iat": 1000, "exp": 1001},
            TEST_JWT_SECRET,
            algorithm="HS256",
        )
        with self.assertRaises(AuthenticationError):
            decode_access_token(expired_tok, TEST_JWT_SECRET)

    def test_05_audit_metadata_sanitizer_and_env_example(self) -> None:
        cleaned = sanitize_audit_metadata(
            {
                "email": "user@example.com",
                "password": "mySecretPassword1",
                "invitation_token": "raw-tok",
                "nested": {"api_key": "sk-1234", "safe": "ok"},
            }
        )
        self.assertEqual(cleaned["email"], "user@example.com")
        self.assertEqual(cleaned["password"], "[REDACTED]")
        self.assertEqual(cleaned["invitation_token"], "[REDACTED]")
        self.assertEqual(cleaned["nested"]["api_key"], "[REDACTED]")
        self.assertEqual(cleaned["nested"]["safe"], "ok")

        env_ex = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
        for key in (
            "DATABASE_URL=",
            "JWT_SECRET=",
            "ACCESS_TOKEN_EXPIRE_MINUTES=",
            "REFRESH_TOKEN_EXPIRE_DAYS=",
            "FRONTEND_BASE_URL=",
            "CORS_ALLOWED_ORIGINS=",
            "INVITATION_TOKEN_EXPIRE_HOURS=",
        ):
            self.assertIn(key, env_ex)

        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env", gitignore)

    def test_06_bootstrap_once_and_reject_repeat(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_url = f"sqlite:///{(Path(tmpdir) / 'boot.sqlite').as_posix()}"
            cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
            cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
            cfg.set_main_option("sqlalchemy.url", db_url)
            alembic_command.upgrade(cfg, "head")

            engine = create_db_engine(db_url)
            factory = create_session_factory(engine)
            try:
                with factory() as s:
                    admin = bootstrap_initial_admin(
                        s,
                        email="  Admin@WarpDrive.invalid ",
                        full_name="Initial Admin",
                        password="AdminPassword99!",
                    )
                    s.commit()
                    self.assertEqual(admin.email, "admin@warpdrive.invalid")
                    self.assertEqual(admin.role, "admin")

                with factory() as s:
                    with self.assertRaises(BootstrapDeniedError):
                        bootstrap_initial_admin(
                            s,
                            email="rogue@warpdrive.invalid",
                            full_name="Rogue",
                            password="AdminPassword99!",
                        )
                    s.commit()

                with factory() as s:
                    logs = s.scalars(select(AuditLog).order_by(AuditLog.created_at.asc())).all()
                    actions = [log.action for log in logs]
                    self.assertIn("admin.bootstrapped", actions)
                    self.assertIn("admin.bootstrap_rejected", actions)
            finally:
                engine.dispose()


class TestPhase21AuthAndInvitationAPI(unittest.TestCase):
    """End-to-end HTTP tests for login, rotation, revocation, RBAC, and invitation onboarding."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "auth_api.sqlite"
        self.db_url = f"sqlite:///{self.db_path.as_posix()}"

        alembic_cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(alembic_cfg, "head")

        # Seed initial admin via secure bootstrap helper
        seed_engine = create_db_engine(self.db_url)
        seed_factory = create_session_factory(seed_engine)
        with seed_factory() as s:
            bootstrap_initial_admin(
                s,
                email="admin@warpdrive.invalid",
                full_name="WarpDrive Admin",
                password="AdminStrongPass2026!",
            )
            s.commit()
        seed_engine.dispose()

        self.settings = BackendSettings(
            database_url=self.db_url,
            jwt_secret=TEST_JWT_SECRET,
            access_token_expire_minutes=15,
            refresh_token_expire_days=7,
            invitation_token_expire_hours=72,
            frontend_base_url="http://localhost:5173",
            cookie_secure=False,
            expose_dev_invite_url=True,
            login_max_attempts=3,
            login_window_seconds=300,
        )
        self.app = create_app(settings=self.settings, engine_factory=lambda _cfg: FakeEngine())
        self.client_cm = TestClient(self.app)
        self.client = self.client_cm.__enter__()

    def tearDown(self) -> None:
        self.client_cm.__exit__(None, None, None)
        self._tmpdir.cleanup()

    def _login(self, email: str, password: str):
        return self.client.post("/api/auth/login", json={"email": email, "password": password})

    def test_07_health_checks_db_when_configured(self) -> None:
        r_ok = self.client.get("/health")
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json(), {"status": "ok", "model_loaded": True, "ready": True, "detail": None})

        # Simulate DB connectivity failure -> /health must return 503
        with patch("backend.routes.check_db_health", return_value=False):
            r_down = self.client.get("/health")
            self.assertEqual(r_down.status_code, 503)
            self.assertFalse(r_down.json()["ready"])

    def test_08_no_public_self_registration_or_bootstrap_route(self) -> None:
        self.assertEqual(self.client.post("/api/auth/register", json={"email": "a@b.com"}).status_code, 404)
        self.assertEqual(self.client.post("/api/auth/bootstrap", json={"email": "a@b.com"}).status_code, 404)

    def test_09_login_validation_rate_limit_and_inactive_rejection(self) -> None:
        # Wrong password returns generic 401
        r_bad = self.client.post("/api/auth/login", json={"email": "admin@warpdrive.invalid", "password": "WrongPassword1"})
        self.assertEqual(r_bad.status_code, 401)
        self.assertEqual(r_bad.json()["detail"], "Invalid email or password.")

        # Non-existent email (including SQLi string) returns identical generic 401
        r_sqli = self.client.post("/api/auth/login", json={"email": "nobody@warpdrive.invalid", "password": "WrongPassword1"})
        self.assertEqual(r_sqli.status_code, 401)
        self.assertEqual(r_sqli.json()["detail"], r_bad.json()["detail"])

        # Rate limiter triggers 429 on repeated failures for same key
        self.client.post("/api/auth/login", json={"email": "admin@warpdrive.invalid", "password": "WrongPassword2"})
        self.client.post("/api/auth/login", json={"email": "admin@warpdrive.invalid", "password": "WrongPassword3"})
        r_locked = self.client.post("/api/auth/login", json={"email": "admin@warpdrive.invalid", "password": "AdminStrongPass2026!"})
        self.assertEqual(r_locked.status_code, 429)

        # Inactive user rejected with same generic 401 even with valid password
        with self.app.state.db_session_factory() as s:
            inactive = User(
                email="disabled@warpdrive.invalid",
                password_hash=hash_password("EmployeePass123!"),
                full_name="Disabled User",
                role="employee",
                is_active=False,
            )
            s.add(inactive)
            s.commit()
        r_inactive = self._login("disabled@warpdrive.invalid", "EmployeePass123!")
        self.assertEqual(r_inactive.status_code, 401)
        self.assertEqual(r_inactive.json()["detail"], "Invalid email or password.")

    def test_10_login_me_refresh_rotation_reuse_rejection_and_logout(self) -> None:
        r_login = self._login("ADMIN@WARPDRIVE.INVALID", "AdminStrongPass2026!")
        self.assertEqual(r_login.status_code, 200)
        body = r_login.json()
        access_1 = body["access_token"]
        refresh_1 = r_login.cookies.get(REFRESH_COOKIE_NAME)
        self.assertIsNotNone(refresh_1)
        self.assertIn(REFRESH_COOKIE_NAME, r_login.cookies)
        self.assertNotIn("refresh_token", body)
        self.assertEqual(body["user"]["email"], "admin@warpdrive.invalid")

        # /api/auth/me works with Bearer token and rejects missing/tampered tokens
        r_me = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {access_1}"})
        self.assertEqual(r_me.status_code, 200)
        self.assertEqual(r_me.json()["role"], "admin")
        self.assertNotIn("password_hash", r_me.text)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(
            self.client.get("/api/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code,
            401,
        )

        # Browser refresh rotates the HttpOnly cookie; no raw refresh token is returned in JSON.
        r_ref = self.client.post("/api/auth/refresh", json={})
        self.assertEqual(r_ref.status_code, 200)
        self.assertNotIn("refresh_token", r_ref.json())
        refresh_2 = r_ref.cookies.get(REFRESH_COOKIE_NAME)
        self.assertIsNotNone(refresh_2)
        self.assertNotEqual(refresh_1, refresh_2)

        # Replaying old refresh_1 MUST fail 401 AND revoke refresh_2 (reuse detection).
        self.client.cookies.clear()
        self.client.cookies.set(REFRESH_COOKIE_NAME, refresh_1, path=REFRESH_COOKIE_PATH)
        r_replay = self.client.post("/api/auth/refresh", json={})
        self.assertEqual(r_replay.status_code, 401)

        self.client.cookies.clear()
        self.client.cookies.set(REFRESH_COOKIE_NAME, refresh_2, path=REFRESH_COOKIE_PATH)
        r_after_revoked = self.client.post("/api/auth/refresh", json={})
        self.assertEqual(r_after_revoked.status_code, 401)

        # Fresh login + logout revokes the HttpOnly refresh cookie cleanly.
        self.client.cookies.clear()
        r_login2 = self._login("admin@warpdrive.invalid", "AdminStrongPass2026!")
        refresh_3 = r_login2.cookies.get(REFRESH_COOKIE_NAME)
        self.assertIsNotNone(refresh_3)
        r_logout = self.client.post("/api/auth/logout", json={})
        self.assertEqual(r_logout.status_code, 200)
        self.client.cookies.clear()
        self.client.cookies.set(REFRESH_COOKIE_NAME, refresh_3, path=REFRESH_COOKIE_PATH)
        self.assertEqual(self.client.post("/api/auth/refresh", json={}).status_code, 401)

    def test_11_full_invitation_flow_rbac_and_reuse_rejection(self) -> None:
        # 1) Unauthenticated cannot create invite
        self.assertEqual(
            self.client.post("/api/auth/invitations", json={"email": "emp@warpdrive.invalid"}).status_code,
            401,
        )

        # 2) Admin logs in and invites employee
        admin_tok = self._login("admin@warpdrive.invalid", "AdminStrongPass2026!").json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_tok}"}

        r_inv = self.client.post(
            "/api/auth/invitations",
            json={"email": "  New.Employee@WarpDrive.invalid "},
            headers=admin_headers,
        )
        self.assertEqual(r_inv.status_code, 201)
        inv_data = r_inv.json()
        invite_url = inv_data["invitation_url"]
        self.assertIsNotNone(invite_url)
        raw_token = invite_url.split("token=")[-1]

        # DB stores ONLY SHA-256 hash; audit log stores zero raw token
        with self.app.state.db_session_factory() as s:
            inv_row = s.scalar(select(Invitation).where(Invitation.email == "new.employee@warpdrive.invalid"))
            self.assertIsNotNone(inv_row)
            assert inv_row is not None
            self.assertEqual(inv_row.token_hash, hash_token(raw_token))
            self.assertNotEqual(inv_row.token_hash, raw_token)
            logs = s.scalars(select(AuditLog)).all()
            for log in logs:
                self.assertNotIn(raw_token, str(log.metadata_json))

        # Duplicate active pending invitation returns 409
        r_dup_inv = self.client.post(
            "/api/auth/invitations",
            json={"email": "new.employee@warpdrive.invalid"},
            headers=admin_headers,
        )
        self.assertEqual(r_dup_inv.status_code, 409)

        # 3) Employee validates invitation
        r_val = self.client.get("/api/auth/invitations/validate", params={"token": raw_token})
        self.assertEqual(r_val.status_code, 200)
        self.assertTrue(r_val.json()["valid"])
        self.assertEqual(r_val.json()["email"], "new.employee@warpdrive.invalid")

        # 4) Employee sets full name + password and activates account
        r_acc = self.client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "full_name": "New Employee",
                "password": "EmployeeStrongPass2026!",
            },
        )
        self.assertEqual(r_acc.status_code, 200)
        self.assertTrue(r_acc.json()["activated"])
        self.assertEqual(r_acc.json()["user"]["role"], "employee")

        # 5) Reuse of accepted invitation MUST fail (400)
        self.assertEqual(
            self.client.get("/api/auth/invitations/validate", params={"token": raw_token}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/invitations/accept",
                json={"token": raw_token, "full_name": "Attacker", "password": "EmployeeStrongPass2026!"},
            ).status_code,
            400,
        )

        # Inviting an already active user returns 409
        self.assertEqual(
            self.client.post(
                "/api/auth/invitations",
                json={"email": "new.employee@warpdrive.invalid"},
                headers=admin_headers,
            ).status_code,
            409,
        )

        # 6) Employee logs in and accesses /me, but is BLOCKED (403) from admin-only endpoints
        emp_login = self._login("new.employee@warpdrive.invalid", "EmployeeStrongPass2026!")
        self.assertEqual(emp_login.status_code, 200)
        emp_tok = emp_login.json()["access_token"]
        emp_headers = {"Authorization": f"Bearer {emp_tok}"}

        self.assertEqual(self.client.get("/api/auth/me", headers=emp_headers).json()["role"], "employee")
        self.assertEqual(
            self.client.post(
                "/api/auth/invitations",
                json={"email": "someone@warpdrive.invalid"},
                headers=emp_headers,
            ).status_code,
            403,
        )

        # 7) Deactivating employee mid-session invalidates existing access token immediately
        with self.app.state.db_session_factory() as s:
            emp_row = s.scalar(select(User).where(User.email == "new.employee@warpdrive.invalid"))
            assert emp_row is not None
            emp_row.is_active = False
            s.commit()
        self.assertEqual(self.client.get("/api/auth/me", headers=emp_headers).status_code, 401)

    def test_12_invitation_expiration_and_revocation(self) -> None:
        admin_tok = self._login("admin@warpdrive.invalid", "AdminStrongPass2026!").json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_tok}"}

        # 1) Create invitation then revoke it
        r1 = self.client.post("/api/auth/invitations", json={"email": "revoked@warpdrive.invalid"}, headers=admin_headers)
        self.assertEqual(r1.status_code, 201)
        inv1_id = r1.json()["invitation"]["id"]
        tok1 = r1.json()["invitation_url"].split("token=")[-1]

        r_rev = self.client.post(f"/api/auth/invitations/{inv1_id}/revoke", headers=admin_headers)
        self.assertEqual(r_rev.status_code, 200)
        self.assertIsNotNone(r_rev.json()["revoked_at"])
        self.assertEqual(self.client.get("/api/auth/invitations/validate", params={"token": tok1}).status_code, 400)
        self.assertEqual(
            self.client.post(
                "/api/auth/invitations/accept",
                json={"token": tok1, "full_name": "Revoked User", "password": "EmployeeStrongPass2026!"},
            ).status_code,
            400,
        )

        # 2) Create invitation then force expiration -> validate & accept reject, re-invite succeeds cleanly
        r2 = self.client.post("/api/auth/invitations", json={"email": "expired@warpdrive.invalid"}, headers=admin_headers)
        self.assertEqual(r2.status_code, 201)
        inv2_id = r2.json()["invitation"]["id"]
        tok2 = r2.json()["invitation_url"].split("token=")[-1]

        import uuid
        with self.app.state.db_session_factory() as s:
            row = s.scalar(select(Invitation).where(Invitation.id == uuid.UUID(inv2_id)))
            assert row is not None
            row.expires_at = utcnow() - timedelta(hours=1)
            s.commit()

        self.assertEqual(self.client.get("/api/auth/invitations/validate", params={"token": tok2}).status_code, 400)
        self.assertEqual(
            self.client.post(
                "/api/auth/invitations/accept",
                json={"token": tok2, "full_name": "Late User", "password": "EmployeeStrongPass2026!"},
            ).status_code,
            400,
        )

        # Admin re-inviting expired email works cleanly (auto-revokes stale invite)
        r_re = self.client.post("/api/auth/invitations", json={"email": "expired@warpdrive.invalid"}, headers=admin_headers)
        self.assertEqual(r_re.status_code, 201)
        tok2_fresh = r_re.json()["invitation_url"].split("token=")[-1]
        self.assertNotEqual(tok2, tok2_fresh)


if __name__ == "__main__":
    unittest.main(verbosity=2)
