"""Phase 107 regression tests for tenant-scoped private-note retention cleanup."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.temporary_memory_service import TemporaryMemoryService
from backend.tenant_models import TenantBase, TenantPrivateConversationNote


class TestPrivateConversationNoteRetention(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        TenantBase.metadata.create_all(self.engine)
        self.employee_a = uuid.uuid4()
        self.employee_b = uuid.uuid4()
        self.now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        self.service = TemporaryMemoryService(cleanup_on_read=False)

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_cleanup_removes_only_notes_at_or_beyond_30_day_boundary(self) -> None:
        with Session(self.engine) as session:
            expired_a = TenantPrivateConversationNote(
                employee_id=self.employee_a,
                note_content="Synthetic old private note A.",
                created_at=self.now - timedelta(days=30),
            )
            recent_a = TenantPrivateConversationNote(
                employee_id=self.employee_a,
                note_content="Synthetic recent private note A.",
                created_at=self.now - timedelta(days=30) + timedelta(microseconds=1),
            )
            expired_b = TenantPrivateConversationNote(
                employee_id=self.employee_b,
                note_content="Synthetic old private note B.",
                created_at=self.now - timedelta(days=31),
            )
            session.add_all([expired_a, recent_a, expired_b])
            session.commit()

            deleted = self.service.cleanup_expired_memories(
                session,
                employee_id=self.employee_a,
                now=self.now,
            )
            session.commit()

            self.assertEqual(deleted, 1)
            remaining_ids = set(
                session.scalars(select(TenantPrivateConversationNote.id)).all()
            )
            self.assertNotIn(expired_a.id, remaining_ids)
            self.assertIn(recent_a.id, remaining_ids)
            self.assertIn(expired_b.id, remaining_ids)


if __name__ == "__main__":
    unittest.main()
