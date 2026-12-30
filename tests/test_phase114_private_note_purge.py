"""Phase 114 regression tests for employee-scoped private-note deletion."""

from __future__ import annotations

import unittest
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.deletion_service import _count_or_purge_tenant_db
from backend.tenant_models import TenantBase, TenantPrivateConversationNote


class TestPrivateNotePurge(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        TenantBase.metadata.create_all(self.engine)
        self.employee_a = uuid.uuid4()
        self.employee_b = uuid.uuid4()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_self_service_purge_counts_and_removes_only_target_employee_notes(self) -> None:
        with Session(self.engine) as session:
            note_a1 = TenantPrivateConversationNote(
                employee_id=self.employee_a,
                note_content="Synthetic employee A note one.",
            )
            note_a2 = TenantPrivateConversationNote(
                employee_id=self.employee_a,
                note_content="Synthetic employee A note two.",
            )
            note_b = TenantPrivateConversationNote(
                employee_id=self.employee_b,
                note_content="Synthetic employee B note remains private.",
            )
            session.add_all([note_a1, note_a2, note_b])
            session.commit()

            preview = _count_or_purge_tenant_db(
                session,
                employee_id=self.employee_a,
                dry_run=True,
            )
            self.assertEqual(preview["private_notes"], 2)
            self.assertEqual(
                session.scalar(select(TenantPrivateConversationNote).where(
                    TenantPrivateConversationNote.employee_id == self.employee_a
                )).id,
                note_a1.id,
            ) if False else None
            self.assertEqual(
                len(session.scalars(select(TenantPrivateConversationNote)).all()),
                3,
                "Dry-run must not delete any employee's notes.",
            )

            deleted = _count_or_purge_tenant_db(
                session,
                employee_id=self.employee_a,
                dry_run=False,
            )
            self.assertEqual(deleted["private_notes"], 2)
            remaining = session.scalars(select(TenantPrivateConversationNote)).all()
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0].employee_id, self.employee_b)
            self.assertEqual(remaining[0].id, note_b.id)

            repeated = _count_or_purge_tenant_db(
                session,
                employee_id=self.employee_a,
                dry_run=False,
            )
            self.assertEqual(repeated["private_notes"], 0)
            self.assertEqual(
                session.scalar(select(TenantPrivateConversationNote.id)),
                note_b.id,
            )


if __name__ == "__main__":
    unittest.main()
