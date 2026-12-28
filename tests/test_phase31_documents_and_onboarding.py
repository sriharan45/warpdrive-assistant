"""Phase 31 automated tests for Admin original document preview/download/extracted text and simplified onboarding."""

from __future__ import annotations

from datetime import timedelta
import io
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import docx
import pymupdf
from fastapi.testclient import TestClient
from sqlalchemy import delete

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app
from backend.config import BackendSettings
from backend.database import create_db_engine, create_session_factory
from backend.embeddings import DeterministicHashEmbeddingProvider
from backend.models import AuditLog, Document, DocumentBlob, Invitation, User, utcnow
from backend.security import hash_activation_code, hash_password, verify_password


def _build_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def _build_docx_bytes() -> bytes:
    d = docx.Document()
    d.add_heading("Workplace Handbook", level=1)
    p = d.add_paragraph("Standard hours require ")
    r_bold = p.add_run("strict adherence")
    r_bold.bold = True
    r_it = p.add_run(" across teams.")
    r_it.italic = True
    d.add_paragraph("Bring badge daily", style="List Bullet")
    table = d.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Tier"
    table.cell(0, 1).text = "Limit"
    table.cell(1, 0).text = "Meals"
    table.cell(1, 1).text = "$45"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


class TestPhase31DocumentsAndOnboarding(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self._tmpdir.name) / 'p31.sqlite').as_posix()}"
        cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")

        self.engine = create_db_engine(self.db_url)
        self.factory = create_session_factory(self.engine)

        with self.factory() as s:
            self.admin = User(
                email="admin.p31@warpdrive.test",
                password_hash=hash_password("AdminStrong123"),
                full_name="Alice Admin",
                role="admin",
                is_active=True,
            )
            self.employee = User(
                email="emp.p31@warpdrive.test",
                password_hash=hash_password("EmpStrong123"),
                full_name="Bob Employee",
                role="employee",
                is_active=True,
            )
            s.add_all([self.admin, self.employee])
            s.commit()

        settings = BackendSettings(
            database_url=self.db_url,
            jwt_secret="phase31-test-jwt-secret-key-min-32-bytes",
            document_storage_provider="neon_db",
            embedding_provider="deterministic",
            llm_provider="gemini",
            gemini_api_key="phase31-fake-secret",
            login_max_attempts=100,
        )
        self.app = create_app(settings=settings)
        self._client_cm = TestClient(self.app)
        self.client = self._client_cm.__enter__()
        self.app.state.embedding_provider = DeterministicHashEmbeddingProvider()

        r_adm = self.client.post(
            "/api/auth/login",
            json={"email": "admin.p31@warpdrive.test", "password": "AdminStrong123"},
        )
        self.assertEqual(r_adm.status_code, 200)
        self.h_admin = {"Authorization": f"Bearer {r_adm.json()['access_token']}"}

        r_emp = self.client.post(
            "/api/auth/login",
            json={"email": "emp.p31@warpdrive.test", "password": "EmpStrong123"},
        )
        self.assertEqual(r_emp.status_code, 200)
        self.h_emp = {"Authorization": f"Bearer {r_emp.json()['access_token']}"}

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)
        self.engine.dispose()
        self._tmpdir.cleanup()

    def test_01_original_preview_download_extracted_text_rbac_and_missing_blob(self) -> None:
        pdf_bytes = _build_pdf_bytes("WarpDrive PTO Policy\nEmployees accrue 18 PTO days per calendar year.")
        docx_bytes = _build_docx_bytes()
        txt_original = "Section A: Hybrid Schedule\n    - Tue/Wed/Thu in office\n\nEnd of file."
        txt_bytes = txt_original.encode("utf-8")

        r_pdf = self.client.post(
            "/api/admin/documents/upload",
            headers=self.h_admin,
            files={"file": ("Leave Policy 2025.pdf", pdf_bytes, "application/pdf")},
            data={"title": "Leave Policy PDF"},
        )
        self.assertEqual(r_pdf.status_code, 201, r_pdf.text)
        pdf_id = r_pdf.json()["id"]

        r_docx = self.client.post(
            "/api/admin/documents/upload",
            headers=self.h_admin,
            files={
                "file": (
                    "handbook.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"title": "Handbook DOCX"},
        )
        self.assertEqual(r_docx.status_code, 201, r_docx.text)
        docx_id = r_docx.json()["id"]

        r_txt = self.client.post(
            "/api/admin/documents/upload",
            headers=self.h_admin,
            files={"file": ("schedule.txt", txt_bytes, "text/plain")},
            data={"title": "Schedule TXT"},
        )
        self.assertEqual(r_txt.status_code, 201, r_txt.text)
        txt_id = r_txt.json()["id"]

        # 1. Admin previews original PDF (/preview metadata + /original inline binary)
        p_pdf = self.client.get(f"/api/admin/documents/{pdf_id}/preview", headers=self.h_admin)
        self.assertEqual(p_pdf.status_code, 200)
        self.assertEqual(p_pdf.json()["file_type"], "pdf")
        self.assertEqual(p_pdf.json()["page_count"], 1)

        raw_pdf_inline = self.client.get(f"/api/admin/documents/{pdf_id}/original", headers=self.h_admin)
        self.assertEqual(raw_pdf_inline.status_code, 200)
        self.assertEqual(raw_pdf_inline.content, pdf_bytes)
        self.assertEqual(raw_pdf_inline.headers.get("content-type"), "application/pdf")
        self.assertEqual(raw_pdf_inline.headers.get("x-content-type-options"), "nosniff")
        self.assertTrue(raw_pdf_inline.headers.get("content-disposition", "").startswith("inline;"))

        # 2. Admin downloads original PDF with exact filename and content
        dl_pdf = self.client.get(f"/api/admin/documents/{pdf_id}/download", headers=self.h_admin)
        self.assertEqual(dl_pdf.status_code, 200)
        self.assertEqual(dl_pdf.content, pdf_bytes)
        self.assertEqual(dl_pdf.headers.get("x-content-type-options"), "nosniff")
        self.assertIn('filename="Leave Policy 2025.pdf"', dl_pdf.headers.get("content-disposition", ""))

        # 3. Admin previews original DOCX (formatting preserved) & TXT (verbatim spacing preserved)
        p_docx = self.client.get(f"/api/admin/documents/{docx_id}/preview", headers=self.h_admin)
        self.assertEqual(p_docx.status_code, 200)
        blocks = p_docx.json()["docx_blocks"]
        self.assertTrue(any(b["kind"] == "heading" and b["level"] == 1 for b in blocks))
        self.assertTrue(
            any(b["kind"] == "paragraph" and any(r["bold"] for r in b["runs"]) for b in blocks)
        )
        self.assertTrue(any(b["kind"] == "list_item" for b in blocks))
        self.assertTrue(any(b["kind"] == "table" and b["rows"][1] == ["Meals", "$45"] for b in blocks))

        p_txt = self.client.get(f"/api/admin/documents/{txt_id}/preview", headers=self.h_admin)
        self.assertEqual(p_txt.status_code, 200)
        self.assertEqual(p_txt.json()["raw_text"], txt_original)

        # Extracted text endpoint returns indexed chunks separately
        ext = self.client.get(f"/api/admin/documents/{pdf_id}/extracted-text", headers=self.h_admin)
        self.assertEqual(ext.status_code, 200)
        self.assertGreaterEqual(ext.json()["total_chunks"], 1)
        self.assertIn("18 PTO days", ext.json()["chunks"][0]["content"])

        # 4 & 5. Employee (403) and Unauthenticated (401) rejected on all original/extracted endpoints
        for suffix in ("preview", "original", "download", "extracted-text"):
            self.assertEqual(self.client.get(f"/api/admin/documents/{pdf_id}/{suffix}").status_code, 401)
            self.assertEqual(
                self.client.get(f"/api/admin/documents/{pdf_id}/{suffix}", headers=self.h_emp).status_code,
                403,
            )

        # 6. Missing original blob returns clear 404 and NEVER substitutes chunks
        with self.factory() as s:
            doc_row = s.get(Document, uuid.UUID(txt_id))
            assert doc_row is not None
            storage_key = doc_row.storage_key
            s.execute(delete(DocumentBlob).where(DocumentBlob.storage_key == storage_key))
            s.commit()

        miss_dl = self.client.get(f"/api/admin/documents/{txt_id}/download", headers=self.h_admin)
        self.assertEqual(miss_dl.status_code, 404)
        self.assertNotIn("Hybrid Schedule", miss_dl.text)
        self.assertNotIn(storage_key, miss_dl.text)

        miss_prev = self.client.get(f"/api/admin/documents/{txt_id}/preview", headers=self.h_admin)
        self.assertEqual(miss_prev.status_code, 404)
        self.assertNotIn("Hybrid Schedule", miss_prev.text)

    def test_02_simplified_invitations_activation_expiry_lockout_and_duplicate_guards(self) -> None:
        # 7. Admin directly generates invitation via POST /api/admin/employees/invitations
        r_inv = self.client.post(
            "/api/admin/employees/invitations",
            headers=self.h_admin,
            json={"email": "new.hire@warpdrive.test"},
        )
        self.assertEqual(r_inv.status_code, 201, r_inv.text)
        d_inv = r_inv.json()
        code = d_inv["activation_code"]
        inv_id = d_inv["employee"]["invitation_id"]
        self.assertEqual(d_inv["employee"]["status"], "pending_activation")

        # 12. Duplicate active invitation blocked with 409
        r_dup = self.client.post(
            "/api/admin/employees/invitations",
            headers=self.h_admin,
            json={"email": "new.hire@warpdrive.test"},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Plaintext code must NOT exist in DB or audit logs
        with self.factory() as s:
            inv_row = s.get(Invitation, uuid.UUID(inv_id))
            assert inv_row is not None
            self.assertEqual(inv_row.activation_code_hash, hash_activation_code("new.hire@warpdrive.test", code))
            logs = s.query(AuditLog).all()
            self.assertFalse(any(code in str(l.metadata_json) for l in logs))

        # 8 & 9. Employee checks email and activates creating their own password
        chk = self.client.post("/api/auth/employee/check-email", json={"email": "new.hire@warpdrive.test"})
        self.assertEqual(chk.status_code, 200)
        self.assertEqual(chk.json()["status"], "pending_activation")

        act = self.client.post(
            "/api/auth/employee/activate",
            json={
                "email": "new.hire@warpdrive.test",
                "activation_code": code,
                "full_name": "New Employee",
                "password": "MyOwnStrongPassword99",
            },
        )
        self.assertEqual(act.status_code, 200, act.text)
        self.assertEqual(act.json()["user"]["email"], "new.hire@warpdrive.test")

        with self.factory() as s:
            created = s.query(User).filter(User.email == "new.hire@warpdrive.test").one()
            self.assertTrue(verify_password("MyOwnStrongPassword99", created.password_hash))

        # 10a. Reused activation code rejected
        reuse = self.client.post(
            "/api/auth/employee/activate",
            json={
                "email": "new.hire@warpdrive.test",
                "activation_code": code,
                "full_name": "Attacker",
                "password": "AnotherPassword123",
            },
        )
        self.assertIn(reuse.status_code, {400, 409})

        # 13. Activated employee and admin can still log in cleanly
        self.assertEqual(
            self.client.post(
                "/api/auth/login",
                json={"email": "new.hire@warpdrive.test", "password": "MyOwnStrongPassword99"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/login",
                json={"email": "admin.p31@warpdrive.test", "password": "AdminStrong123"},
            ).status_code,
            200,
        )

        # 10b. Expired code rejected cleanly and listed as expired on admin directory
        r_exp_inv = self.client.post(
            "/api/admin/employees/invitations",
            headers=self.h_admin,
            json={"email": "expired.emp@warpdrive.test"},
        )
        self.assertEqual(r_exp_inv.status_code, 201)
        exp_id = r_exp_inv.json()["employee"]["invitation_id"]
        exp_code = r_exp_inv.json()["activation_code"]
        with self.factory() as s:
            row = s.get(Invitation, uuid.UUID(exp_id))
            assert row is not None
            row.expires_at = utcnow() - timedelta(minutes=5)
            s.commit()

        r_exp_try = self.client.post(
            "/api/auth/employee/activate",
            json={
                "email": "expired.emp@warpdrive.test",
                "activation_code": exp_code,
                "full_name": "Expired User",
                "password": "StrongPassword123",
            },
        )
        self.assertEqual(r_exp_try.status_code, 400)
        emp_list = self.client.get("/api/admin/employees?status=expired", headers=self.h_admin).json()
        self.assertTrue(any(item["email"] == "expired.emp@warpdrive.test" for item in emp_list["items"]))

        # Regenerating expired invitation issues fresh working code and keeps no duplicate active row
        r_regen = self.client.post(
            f"/api/admin/employees/invitations/{exp_id}/regenerate",
            headers=self.h_admin,
        )
        self.assertEqual(r_regen.status_code, 201)
        self.assertNotEqual(r_regen.json()["activation_code"], exp_code)

        # 11. Failed attempt limit (5) locks invitation and blocks further guesses
        r_lock_inv = self.client.post(
            "/api/admin/employees/invitations",
            headers=self.h_admin,
            json={"email": "locked.p31@warpdrive.test"},
        )
        self.assertEqual(r_lock_inv.status_code, 201)
        valid_lock_code = r_lock_inv.json()["activation_code"]
        for _ in range(4):
            r_bad = self.client.post(
                "/api/auth/employee/activate",
                json={
                    "email": "locked.p31@warpdrive.test",
                    "activation_code": "WD-WRONG-CODE",
                    "full_name": "Lock Test",
                    "password": "StrongPassword123",
                },
            )
            self.assertEqual(r_bad.status_code, 400)

        r_fifth = self.client.post(
            "/api/auth/employee/activate",
            json={
                "email": "locked.p31@warpdrive.test",
                "activation_code": "WD-WRONG-CODE",
                "full_name": "Lock Test",
                "password": "StrongPassword123",
            },
        )
        self.assertEqual(r_fifth.status_code, 429)

        # Even correct code rejected once locked
        r_after_lock = self.client.post(
            "/api/auth/employee/activate",
            json={
                "email": "locked.p31@warpdrive.test",
                "activation_code": valid_lock_code,
                "full_name": "Lock Test",
                "password": "StrongPassword123",
            },
        )
        self.assertEqual(r_after_lock.status_code, 429)


if __name__ == "__main__":
    unittest.main()
