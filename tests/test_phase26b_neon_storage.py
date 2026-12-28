"""Phase 26B automated tests for Neon PostgreSQL document binary storage (DocumentBlob + NeonDocumentStorage)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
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
import docx
from fastapi.testclient import TestClient
import pymupdf
from sqlalchemy import event, func, inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateTable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app
from backend.config import load_backend_settings
from backend.database import create_db_engine, create_session_factory
from backend.models import (
    AuditLog,
    Document,
    DocumentBlob,
    DocumentChunk,
    MessageCitation,
    User,
)
from backend.security import hash_password
from tests.tenant_test_helpers import TEST_TENANT_ENCRYPTION_KEY, seed_test_tenant_databases
from backend.storage import (
    InvalidUploadError,
    MAX_UPLOAD_FILE_BYTES,
    NeonDocumentStorage,
    StorageConfigError,
    StorageError,
    UploadTooLargeError,
    build_safe_storage_key,
    validate_storage_key,
)


def _make_synthetic_pdf(pages_text: list[str]) -> bytes:
    doc = pymupdf.open()
    try:
        for text in pages_text:
            page = doc.new_page()
            page.insert_text((72, 72), text, fontsize=11)
        return doc.tobytes()
    finally:
        doc.close()


def _make_synthetic_docx(paragraphs: list[tuple[str, str]]) -> bytes:
    d = docx.Document()
    for kind, text in paragraphs:
        if kind == "heading":
            d.add_heading(text, level=1)
        else:
            d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _alembic_upgrade(db_url: str, rev: str = "head") -> None:
    cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    alembic_command.upgrade(cfg, rev)


def _alembic_downgrade(db_url: str, rev: str) -> None:
    cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    alembic_command.downgrade(cfg, rev)


class TestPhase26BStorageAdapterAndSchema(unittest.TestCase):
    """Section 8A: Unit tests for NeonDocumentStorage, DocumentBlob schema, and startup guards."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.db_url = f"sqlite:///{(self.tmp_path / 'adapter_26b.sqlite').as_posix()}"
        _alembic_upgrade(self.db_url, "head")
        self.engine = create_db_engine(self.db_url)
        self.factory = create_session_factory(self.engine)

    def tearDown(self) -> None:
        self.engine.dispose()
        self._tmpdir.cleanup()

    def test_01_postgresql_ddl_and_alembic_0005_downgrade_upgrade(self) -> None:
        # 1. Inspect PostgreSQL DDL compilation for DocumentBlob
        ddl = str(CreateTable(DocumentBlob.__table__).compile(dialect=postgresql.dialect()))
        self.assertIn("CREATE TABLE document_blobs", ddl)
        self.assertIn("content_bytes BYTEA NOT NULL", ddl)
        self.assertIn("storage_key VARCHAR(512) NOT NULL", ddl)
        self.assertIn("REFERENCES documents (id) ON DELETE CASCADE", ddl)
        self.assertIn("CONSTRAINT ck_document_blobs_document_blob_file_size_positive CHECK (file_size > 0)", ddl)

        # 2. Verify indexes exist cleanly at Alembic head
        inspector = inspect(self.engine)
        tables = set(inspector.get_table_names())
        self.assertIn("document_blobs", tables)
        blob_indexes = {idx["name"] for idx in inspector.get_indexes("document_blobs")}
        self.assertIn("ix_document_blobs_storage_key", blob_indexes)
        self.assertIn("ix_document_blobs_checksum_sha256", blob_indexes)
        self.assertIn("uq_document_blobs_document_id", blob_indexes)

        # 3. Dispose engine cleanly, downgrade 0005 -> 0004 -> upgrade back to 0005
        self.engine.dispose()
        _alembic_downgrade(self.db_url, "20261202_0004")
        check_engine = create_db_engine(self.db_url)
        try:
            self.assertNotIn("document_blobs", set(inspect(check_engine).get_table_names()))
        finally:
            check_engine.dispose()

        _alembic_upgrade(self.db_url, "head")
        self.engine = create_db_engine(self.db_url)
        self.factory = create_session_factory(self.engine)
        self.assertIn("document_blobs", set(inspect(self.engine).get_table_names()))

    def test_02_neon_storage_crud_lightweight_exists_and_checksum_integrity(self) -> None:
        storage = NeonDocumentStorage(self.factory)
        payload = b"WarpDrive policy manual binary content v1\nLine two."
        digest = hashlib.sha256(payload).hexdigest()
        key = build_safe_storage_key(uuid.uuid4(), digest, "txt")

        # Missing object checks
        self.assertFalse(storage.exists(key))
        self.assertFalse(storage.delete_object(key))
        with self.assertRaises(FileNotFoundError):
            storage.get_bytes(key)

        # Store bytes & verify
        returned_key = storage.put_bytes(key, payload, content_type="text/plain")
        self.assertEqual(returned_key, key)

        # Verify exists() uses lightweight SELECT 1 without fetching content_bytes column
        captured_sql: list[str] = []

        def _capture_sql(conn, cursor, statement, parameters, context, executemany):
            captured_sql.append(statement)

        event.listen(self.engine, "before_cursor_execute", _capture_sql)
        try:
            self.assertTrue(storage.exists(key))
        finally:
            event.remove(self.engine, "before_cursor_execute", _capture_sql)

        self.assertGreaterEqual(len(captured_sql), 1)
        exists_sql = " ".join(captured_sql).lower()
        self.assertIn("document_blobs", exists_sql)
        self.assertNotIn("content_bytes", exists_sql)

        # Read back matches exact bytes
        self.assertEqual(storage.get_bytes(key), payload)

        # Duplicate storage_key raises StorageError (immutable content-addressed key guard)
        with self.assertRaises(StorageError):
            storage.put_bytes(key, payload, content_type="text/plain")

        # Corrupt stored bytes in DB -> get_bytes detects SHA-256 mismatch
        with self.factory() as s:
            row = s.scalar(select(DocumentBlob).where(DocumentBlob.storage_key == key))
            assert row is not None
            row.content_bytes = b"corrupted payload bytes"
            s.commit()

        with self.assertRaises(StorageError) as ctx:
            storage.get_bytes(key)
        self.assertIn("sha-256", str(ctx.exception).lower())

        # Delete object removes row cleanly
        self.assertTrue(storage.delete_object(key))
        self.assertFalse(storage.exists(key))

    def test_03_validation_errors_missing_session_factory_and_no_silent_fallback(self) -> None:
        # Missing session factory must raise StorageConfigError on instantiation
        with self.assertRaises(StorageConfigError):
            NeonDocumentStorage(None)

        storage = NeonDocumentStorage(self.factory, max_bytes=128)
        key = build_safe_storage_key(uuid.uuid4(), "a" * 64, "txt")
        with self.assertRaises(InvalidUploadError):
            storage.put_bytes(key, b"", content_type="text/plain")
        with self.assertRaises(InvalidUploadError):
            storage.put_bytes(key, "not-bytes", content_type="text/plain")  # type: ignore[arg-type]
        with self.assertRaises(UploadTooLargeError):
            storage.put_bytes(key, b"x" * 129, content_type="text/plain")

        # Unsafe keys rejected (path traversal & null bytes)
        for bad_key in ["../etc/passwd", "/absolute/key.txt", "tenant/abc\\escape.txt", "bad\x00key.txt"]:
            with self.assertRaises(StorageError):
                validate_storage_key(bad_key)

        # Startup guard: DOCUMENT_STORAGE_PROVIDER=neon_db without DATABASE_URL fails loudly (no fallback)
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": "",
                "DOCUMENT_STORAGE_PROVIDER": "neon_db",
                "JWT_SECRET": "test-phase26b-jwt-secret-key-min-32",
            },
            clear=False,
        ):
            settings = load_backend_settings()
            self.assertEqual(settings.document_storage_provider, "neon_db")
            app = create_app(settings)
            with TestClient(app):
                self.assertIsNone(app.state.document_storage)
                self.assertEqual(app.state.storage_error, "Document storage initialization failed.")

        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": "",
                "DOCUMENT_STORAGE_PROVIDER": "neon_db",
                "TINYLM_FAIL_FAST_ON_STARTUP": "true",
                "JWT_SECRET": "test-phase26b-jwt-secret-key-min-32",
            },
            clear=False,
        ):
            settings_ff = load_backend_settings()
            app_ff = create_app(settings_ff)
            with self.assertRaises(StorageConfigError):
                with TestClient(app_ff):
                    pass

        # Unknown storage provider rejected cleanly at config load
        with patch.dict(
            os.environ,
            {"DOCUMENT_STORAGE_PROVIDER": "invalid_provider"},
            clear=False,
        ):
            with self.assertRaises(ValueError):
                load_backend_settings()


class TestPhase26BLifecycleIntegrationAndBoundary(unittest.TestCase):
    """Sections 8B & 8C: FastAPI + NeonDocumentStorage lifecycle, rollback, RBAC, 15MB boundary, concurrency."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.db_url = f"sqlite:///{(self.tmp_path / 'api_phase26b.sqlite').as_posix()}"
        _alembic_upgrade(self.db_url, "head")

        self.env_patch = patch.dict(
            os.environ,
            {
                "DATABASE_URL": self.db_url,
                "JWT_SECRET": "test-phase26b-jwt-secret-key-minimum-32-chars",
                "DOCUMENT_STORAGE_PROVIDER": "neon_db",
                "EMBEDDING_PROVIDER": "deterministic",
                "LLM_PROVIDER": "tinylm",
                "CHUNK_SIZE": "320",
                "CHUNK_OVERLAP": "60",
                "TENANT_SECRET_ENCRYPTION_KEY": TEST_TENANT_ENCRYPTION_KEY,
            },
        )
        self.env_patch.start()

        engine = create_db_engine(self.db_url)
        factory = create_session_factory(engine)
        with factory() as s:
            admin = User(
                email="admin@warpdrive.local",
                password_hash=hash_password("AdminSecret123"),
                full_name="Warp Admin",
                role="admin",
                is_active=True,
            )
            emp = User(
                email="employee@warpdrive.local",
                password_hash=hash_password("EmployeePass123"),
                full_name="Warp Employee",
                role="employee",
                is_active=True,
            )
            s.add_all([admin, emp])
            s.commit()
        seed_test_tenant_databases(factory, self.tmp_path)
        engine.dispose()

        self.settings = load_backend_settings()
        self.app = create_app(self.settings)
        self._client_cm = TestClient(self.app)
        self.client = self._client_cm.__enter__()

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)
        self.env_patch.stop()
        self._tmpdir.cleanup()

    def _login(self, email: str, password: str) -> str:
        resp = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()["access_token"]

    def test_01_pdf_docx_txt_upload_reindex_replace_delete_and_citation_preservation(self) -> None:
        self.assertEqual(self.app.state.document_storage.provider_name, "neon_db")
        admin_headers = {"Authorization": f"Bearer {self._login('admin@warpdrive.local', 'AdminSecret123')}"}
        emp_headers = {"Authorization": f"Bearer {self._login('employee@warpdrive.local', 'EmployeePass123')}"}

        # 1. Upload PDF, DOCX, TXT into document_blobs
        pdf_bytes = _make_synthetic_pdf(
            ["Travel Policy: International flights over six hours qualify for premium economy booking."]
        )
        docx_bytes = _make_synthetic_docx(
            [("heading", "Leave Guidelines"), ("p", "Annual paid time off accrues at twenty days per year.")]
        )
        txt_bytes = b"Security Policy: Hardware security keys are mandatory for engineering staging access."

        uploads = [
            ("travel.pdf", pdf_bytes, "application/pdf", "Travel Policy"),
            (
                "leave.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "Leave Guidelines",
            ),
            ("security.txt", txt_bytes, "text/plain", "Security Policy"),
        ]
        doc_ids: list[str] = []
        for fname, content, mime, title in uploads:
            r = self.client.post(
                "/api/admin/documents/upload",
                headers=admin_headers,
                data={"title": title},
                files={"file": (fname, content, mime)},
            )
            self.assertEqual(r.status_code, 201, r.text)
            payload = r.json()
            self.assertEqual(payload["status"], "indexed")
            self.assertGreater(payload["chunk_count"], 0)
            self.assertNotIn("storage_key", payload)
            doc_ids.append(payload["id"])

        pdf_id, docx_id, txt_id = doc_ids
        with self.app.state.db_session_factory() as s:
            blobs = s.scalars(select(DocumentBlob)).all()
            self.assertEqual(len(blobs), 3)
            linked_ids = {str(b.document_id) for b in blobs}
            self.assertEqual(linked_ids, {pdf_id, docx_id, txt_id})

        # 2. Employee RAG chat creates grounded answer + MessageCitation snapshot
        r_chat = self.client.post(
            "/api/chat/ask",
            headers=emp_headers,
            json={"question": "What does the Travel Policy say about international flights?"},
        )
        self.assertEqual(r_chat.status_code, 200, r_chat.text)
        chat_body = r_chat.json()
        assistant_msg_id = chat_body["assistant_message_id"]

        # 3. Re-index DOCX retrieves bytes cleanly from document_blobs without adding blobs
        r_re = self.client.post(f"/api/admin/documents/{docx_id}/reindex", headers=admin_headers)
        self.assertEqual(r_re.status_code, 200, r_re.text)
        self.assertEqual(r_re.json()["status"], "indexed")
        with self.app.state.db_session_factory() as s:
            self.assertEqual(s.scalar(select(func.count(DocumentBlob.id))), 3)

        # 4. Replace TXT with identical content (replace_existing=true) must succeed cleanly (no duplicate-key error)
        r_rep_same = self.client.post(
            "/api/admin/documents/upload",
            headers=admin_headers,
            data={"title": "Security Policy", "replace_existing": "true"},
            files={"file": ("security.txt", txt_bytes, "text/plain")},
        )
        self.assertEqual(r_rep_same.status_code, 201, r_rep_same.text)
        self.assertEqual(r_rep_same.json()["id"], txt_id)

        # 5. Uploading a new version (modified checksum) creates a new document and blob (total blobs = 4)
        updated_txt = b"Security Policy v2: Hardware security keys plus biometric verification are mandatory."
        r_rep_new = self.client.post(
            "/api/admin/documents/upload",
            headers=admin_headers,
            data={"title": "Security Policy v2", "replace_existing": "true"},
            files={"file": ("security.txt", updated_txt, "text/plain")},
        )
        self.assertEqual(r_rep_new.status_code, 201, r_rep_new.text)
        txt_v2_id = r_rep_new.json()["id"]
        with self.app.state.db_session_factory() as s:
            self.assertEqual(s.scalar(select(func.count(DocumentBlob.id))), 4)
            txt_blob = s.scalar(select(DocumentBlob).where(DocumentBlob.document_id == uuid.UUID(txt_v2_id)))
            assert txt_blob is not None
            self.assertEqual(txt_blob.content_bytes, updated_txt)

        # 6. Delete PDF reclaims DocumentBlob row, clears chunks, preserves MessageCitation snapshot & deleted tombstone
        r_del = self.client.delete(f"/api/admin/documents/{pdf_id}", headers=admin_headers)
        self.assertEqual(r_del.status_code, 200, r_del.text)
        self.assertTrue(r_del.json()["deleted"])

        with self.app.state.db_session_factory() as s:
            self.assertEqual(s.scalar(select(func.count(DocumentBlob.id))), 3)
            self.assertIsNone(
                s.scalar(select(DocumentBlob).where(DocumentBlob.document_id == uuid.UUID(pdf_id)))
            )
            self.assertEqual(
                s.scalar(select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == uuid.UUID(pdf_id))),
                0,
            )
            deleted_doc = s.scalar(select(Document).where(Document.id == uuid.UUID(pdf_id)))
            assert deleted_doc is not None
            self.assertEqual(deleted_doc.status, "deleted")

        # Historical citation endpoint remains accessible even after PDF blob & chunks are deleted
        r_cit = self.client.get(f"/api/chat/messages/{assistant_msg_id}/citations", headers=emp_headers)
        self.assertEqual(r_cit.status_code, 200, r_cit.text)

        # Re-uploading identical PDF succeeds after deletion
        r_reup = self.client.post(
            "/api/admin/documents/upload",
            headers=admin_headers,
            data={"title": "Travel Policy Reuploaded"},
            files={"file": ("travel.pdf", pdf_bytes, "application/pdf")},
        )
        self.assertEqual(r_reup.status_code, 201, r_reup.text)

    def test_02_rbac_sqli_like_metadata_and_rollback_consistency(self) -> None:
        emp_headers = {"Authorization": f"Bearer {self._login('employee@warpdrive.local', 'EmployeePass123')}"}
        admin_headers = {"Authorization": f"Bearer {self._login('admin@warpdrive.local', 'AdminSecret123')}"}

        # Unauthenticated & employee blocked from admin storage operations
        self.assertEqual(self.client.get("/api/admin/documents").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/admin/documents/upload",
                headers=emp_headers,
                files={"file": ("emp.txt", b"denied", "text/plain")},
            ).status_code,
            403,
        )

        # SQL-injection-like title and path-traversal filename safely parameterized & sanitized
        malicious_title = "Policy'; DROP TABLE document_blobs; --"
        r_sqli = self.client.post(
            "/api/admin/documents/upload",
            headers=admin_headers,
            data={"title": malicious_title},
            files={"file": ("../../etc/passwd.txt", b"Safe content despite hostile metadata.", "text/plain")},
        )
        self.assertEqual(r_sqli.status_code, 201, r_sqli.text)
        doc_id = r_sqli.json()["id"]
        with self.app.state.db_session_factory() as s:
            doc_row = s.scalar(select(Document).where(Document.id == uuid.UUID(doc_id)))
            assert doc_row is not None
            self.assertNotIn("..", doc_row.storage_key)
            self.assertTrue(doc_row.storage_key.startswith("documents/"))
            self.assertEqual(s.scalar(select(func.count(DocumentBlob.id))), 1)

        # Delete storage failure rolls back DB cleanly and returns HTTP 503 (no partial deleted state)
        with patch.object(self.app.state.document_storage, "delete_object", side_effect=StorageError("db write outage")):
            r_fail_del = self.client.delete(f"/api/admin/documents/{doc_id}", headers=admin_headers)
            self.assertEqual(r_fail_del.status_code, 503)

        with self.app.state.db_session_factory() as s:
            doc_after = s.scalar(select(Document).where(Document.id == uuid.UUID(doc_id)))
            assert doc_after is not None
            self.assertEqual(doc_after.status, "indexed")
            self.assertGreater(
                s.scalar(select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == uuid.UUID(doc_id))),
                0,
            )
            self.assertEqual(s.scalar(select(func.count(DocumentBlob.id))), 1)

        # Unexpected upload failure after put_bytes rolls back orphan blob cleanly
        with patch.object(
            self.app.state.document_storage, "link_document", side_effect=SQLAlchemyError("link failure")
        ):
            with self.assertRaises(SQLAlchemyError):
                self.client.post(
                    "/api/admin/documents/upload",
                    headers=admin_headers,
                    data={"title": "Rollback Test"},
                    files={"file": ("rollback.txt", b"Unique rollback test payload bytes.", "text/plain")},
                )

        with self.app.state.db_session_factory() as s:
            # Only the first document's blob remains; orphan rollback blob was cleaned up
            self.assertEqual(s.scalar(select(func.count(DocumentBlob.id))), 1)

    def test_03_15mb_boundary_and_concurrent_storage_operations(self) -> None:
        admin_headers = {"Authorization": f"Bearer {self._login('admin@warpdrive.local', 'AdminSecret123')}"}

        # 1. Exact 15 MB boundary TXT succeeds through FastAPI -> document_blobs
        exact_15mb = (b"WarpDrive 15MB boundary record line.\n" * ((MAX_UPLOAD_FILE_BYTES // 37) + 1))[:MAX_UPLOAD_FILE_BYTES]
        self.assertEqual(len(exact_15mb), MAX_UPLOAD_FILE_BYTES)

        r_exact = self.client.post(
            "/api/admin/documents/upload",
            headers=admin_headers,
            data={"title": "Boundary 15MB Exact"},
            files={"file": ("exact_15mb.txt", exact_15mb, "text/plain")},
        )
        self.assertEqual(r_exact.status_code, 201, r_exact.text)
        doc_id = r_exact.json()["id"]
        with self.app.state.db_session_factory() as s:
            blob = s.scalar(select(DocumentBlob).where(DocumentBlob.document_id == uuid.UUID(doc_id)))
            assert blob is not None
            self.assertEqual(blob.file_size, MAX_UPLOAD_FILE_BYTES)
            self.assertEqual(len(blob.content_bytes), MAX_UPLOAD_FILE_BYTES)

        # 2. 15 MB + 1 byte rejected with 413 and creates no blob
        over_limit = exact_15mb + b"X"
        r_over = self.client.post(
            "/api/admin/documents/upload",
            headers=admin_headers,
            data={"title": "Over 15MB"},
            files={"file": ("over_15mb.txt", over_limit, "text/plain")},
        )
        self.assertEqual(r_over.status_code, 413)
        with self.app.state.db_session_factory() as s:
            self.assertEqual(s.scalar(select(func.count(DocumentBlob.id))), 1)

        # 3. Concurrent put_bytes and get_bytes on NeonDocumentStorage (bounded semaphore & session cleanup)
        # Note: SQLite serializes file-level writes briefly, so use a short timeout-friendly engine pool in unit stress
        storage = NeonDocumentStorage(self.app.state.db_session_factory, max_concurrent_transfers=2)
        items: list[tuple[str, bytes]] = []
        for idx in range(4):
            payload = f"concurrent-blob-{idx}-".encode("utf-8") + (b"Z" * 8192)
            digest = hashlib.sha256(payload).hexdigest()
            key = build_safe_storage_key(uuid.uuid4(), digest, "txt")
            items.append((key, payload))

        with ThreadPoolExecutor(max_workers=4) as pool:
            put_futures = [pool.submit(storage.put_bytes, k, p, "text/plain") for k, p in items]
            results = [f.result() for f in put_futures]
        self.assertEqual(len(results), 4)

        with ThreadPoolExecutor(max_workers=6) as pool:
            get_futures = [pool.submit(storage.get_bytes, k) for k, _ in items for _ in range(2)]
            fetched = [f.result() for f in get_futures]
        self.assertEqual(len(fetched), 8)
        for idx, (_, expected) in enumerate(items):
            self.assertEqual(fetched[idx * 2], expected)
            self.assertEqual(fetched[idx * 2 + 1], expected)


if __name__ == "__main__":
    unittest.main()
