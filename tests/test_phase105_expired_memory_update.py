"""Phase 105 regression tests for expired temporary-memory lifecycle."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.temporary_memory_service import TemporaryMemoryService
from backend.tenant_models import TenantBase, TenantTemporaryMemory


class TestExpiredTemporaryMemoryUpdate(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        TenantBase.metadata.create_all(self.engine)
        self.employee_id = uuid.uuid4()
        self.now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        self.service = TemporaryMemoryService(default_retention_days=30, cleanup_on_read=False)

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_expired_memory_cannot_be_revived_by_extending_retention(self) -> None:
        with Session(self.engine) as session:
            row = TenantTemporaryMemory(
                employee_id=self.employee_id,
                memory_content="Synthetic task that has expired.",
                memory_type="task",
                created_at=self.now - timedelta(days=31),
                updated_at=self.now - timedelta(days=31),
                expires_at=self.now,
                status="active",
            )
            session.add(row)
            session.commit()
            memory_id = row.id

            updated = self.service.update_memory(
                session,
                employee_id=self.employee_id,
                memory_id=memory_id,
                memory_content="Attempted resurrection of expired task.",
                duration_days=30,
                now=self.now,
            )

            self.assertIsNone(updated)
            persisted = session.scalar(
                select(TenantTemporaryMemory).where(TenantTemporaryMemory.id == memory_id)
            )
            self.assertIsNone(persisted)

    def test_unexpired_memory_can_still_be_updated(self) -> None:
        with Session(self.engine) as session:
            created = self.service.create_memory(
                session,
                employee_id=self.employee_id,
                memory_content="Synthetic active task.",
                now=self.now,
            )
            updated = self.service.update_memory(
                session,
                employee_id=self.employee_id,
                memory_id=created.id,
                memory_content="Synthetic updated active task.",
                duration_days=7,
                now=self.now + timedelta(hours=1),
            )

            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(updated.memory_content, "Synthetic updated active task.")
            self.assertEqual(updated.expires_at, self.now + timedelta(hours=1, days=7))


    def test_foreign_employee_cannot_read_update_or_delete_memory(self) -> None:
        other_employee_id = uuid.uuid4()
        with Session(self.engine) as session:
            owned = self.service.create_memory(
                session,
                employee_id=self.employee_id,
                memory_content="Synthetic employee-owned task.",
                now=self.now,
            )
            session.commit()

            self.assertIsNone(
                self.service.get_memory(
                    session,
                    employee_id=other_employee_id,
                    memory_id=owned.id,
                    now=self.now,
                )
            )
            self.assertIsNone(
                self.service.update_memory(
                    session,
                    employee_id=other_employee_id,
                    memory_id=owned.id,
                    memory_content="Unauthorized replacement attempt.",
                    now=self.now + timedelta(minutes=1),
                )
            )
            self.assertFalse(
                self.service.delete_memory(
                    session,
                    employee_id=other_employee_id,
                    memory_id=owned.id,
                )
            )

            persisted = session.scalar(
                select(TenantTemporaryMemory).where(TenantTemporaryMemory.id == owned.id)
            )
            self.assertIsNotNone(persisted)
            self.assertEqual(persisted.memory_content, "Synthetic employee-owned task.")


    def test_get_memory_hides_expired_record_at_exact_boundary(self) -> None:
        with Session(self.engine) as session:
            row = TenantTemporaryMemory(
                employee_id=self.employee_id,
                memory_content="Synthetic expired task for direct lookup.",
                memory_type="task",
                created_at=self.now - timedelta(days=30),
                updated_at=self.now - timedelta(days=30),
                expires_at=self.now,
                status="active",
            )
            session.add(row)
            session.commit()

            self.assertIsNone(
                self.service.get_memory(
                    session,
                    employee_id=self.employee_id,
                    memory_id=row.id,
                    now=self.now,
                )
            )
            self.assertIsNotNone(
                self.service.get_memory(
                    session,
                    employee_id=self.employee_id,
                    memory_id=row.id,
                    now=self.now - timedelta(microseconds=1),
                )
            )


if __name__ == "__main__":
    unittest.main()
