"""Phase 37 tests for contextual task recall, relative dates, retention and API budgets."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest
import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import BackendSettings
from backend.memory_budget import memory_api_budget_available, record_memory_api_usage
from backend.memory_classifier import MemoryClassifier, _extract_rule_event_date
from backend.memory_service import should_search_mem0_for_question
from backend.models import Base, User
from backend.security import hash_password
from backend.temporary_memory_service import TemporaryMemoryService
from backend.tenant_models import TenantBase, TenantPrivateConversationNote, TenantTemporaryMemory


class TestPhase37ContextMemory(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        TenantBase.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.factory() as session:
            self.employee_a = User(
                email="phase37-a@example.test",
                password_hash=hash_password("StrongPhase37PasswordA"),
                full_name="Employee A",
                role="employee",
                is_active=True,
            )
            self.employee_b = User(
                email="phase37-b@example.test",
                password_hash=hash_password("StrongPhase37PasswordB"),
                full_name="Employee B",
                role="employee",
                is_active=True,
            )
            session.add_all([self.employee_a, self.employee_b])
            session.commit()
            self.employee_a_id = self.employee_a.id
            self.employee_b_id = self.employee_b.id

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_relative_deadlines_use_original_message_date(self) -> None:
        self.assertEqual(
            _extract_rule_event_date(
                "Good morning, I have 2 pending tasks and will complete them in 8days.",
                "2026-12-17",
            ),
            datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            _extract_rule_event_date("I am planning leave after 10 days.", "2026-12-17"),
            datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc),
        )
        # Two days later, the current leave plan is anchored to its own message date,
        # while the earlier task completion date remains anchored to the Day 1 message.
        leave_date_day3 = _extract_rule_event_date(
            "I am planning leave after 10 days.",
            "2026-12-19",
        )
        task_completion_date_day1 = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(leave_date_day3, datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc))
        self.assertEqual((leave_date_day3 - task_completion_date_day1).days, 4)

        classifier = MemoryClassifier(gemini_api_key="must-not-be-called")
        result = classifier.classify(
            "I have 2 pending tasks and will complete them in 8 days.",
            current_date_iso="2026-12-17",
            use_llm=False,
        )
        self.assertEqual(result.classification, "TEMPORARY")
        self.assertEqual(result.temporary_items[0].event_at, datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc))
        self.assertFalse(result.llm_attempted)
        service = TemporaryMemoryService(default_retention_days=30, default_top_k=5)
        with self.factory() as session:
            stored = service.create_memory(
                session,
                employee_id=self.employee_a_id,
                memory_content=result.temporary_items[0].content,
                memory_type=result.temporary_items[0].memory_type,
                event_at=result.temporary_items[0].event_at,
                duration_days=result.temporary_items[0].duration_days,
                now=datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc),
            )
            self.assertEqual(
                stored.expires_at,
                datetime(2027, 1, 16, 9, 0, tzinfo=timezone.utc),
            )

    def test_leave_readiness_retrieves_tasks_without_shared_keywords(self) -> None:
        service = TemporaryMemoryService(default_retention_days=30, default_top_k=5)
        day0 = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
        completion_date = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
        with self.factory() as session:
            item = service.create_memory(
                session,
                employee_id=self.employee_a_id,
                memory_content="I have 2 pending tasks and will complete them in 8 days.",
                memory_type="task",
                event_at=completion_date,
                now=day0,
            )
            session.commit()
            results = service.search_relevant_memories(
                session,
                employee_id=self.employee_a_id,
                query="I am planning to take leave after 10 days.",
                limit=5,
                now=day0 + timedelta(days=2),
            )
            self.assertIn(item.id, [entry.id for entry in results])
            self.assertEqual(results[0].event_at, completion_date)

    def test_temporary_records_have_30_day_maximum_and_are_physically_cleaned(self) -> None:
        service = TemporaryMemoryService(default_retention_days=90, default_top_k=5)
        self.assertEqual(service.default_retention_days, 30)
        day0 = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
        with self.factory() as session:
            item = service.create_memory(
                session,
                employee_id=self.employee_a_id,
                memory_content="Planning a milestone in two months.",
                memory_type="plan",
                event_at=day0 + timedelta(days=60),
                duration_days=90,
                now=day0,
            )
            self.assertEqual(item.expires_at, day0 + timedelta(days=30))
            session.add(
                TenantPrivateConversationNote(
                    employee_id=self.employee_a_id,
                    note_content="Old temporary note",
                    recorded_date="2026-11-01",
                    created_at=day0 - timedelta(days=31),
                )
            )
            session.commit()
            deleted = service.cleanup_expired_memories(
                session,
                employee_id=self.employee_a_id,
                now=day0 + timedelta(days=31),
            )
            session.commit()
            self.assertGreaterEqual(deleted, 2)
            self.assertEqual(session.query(TenantTemporaryMemory).count(), 0)
            self.assertEqual(session.query(TenantPrivateConversationNote).count(), 0)

    def test_mem0_search_is_limited_to_personal_recall_intent(self) -> None:
        self.assertTrue(should_search_mem0_for_question("What is my name?"))
        self.assertTrue(should_search_mem0_for_question("What did I tell you earlier?"))
        self.assertTrue(should_search_mem0_for_question("What tasks and preferences did I tell you earlier?"))
        self.assertTrue(should_search_mem0_for_question("Can I take leave after 10 days?"))
        self.assertTrue(should_search_mem0_for_question("Can I take Friday off?"))
        self.assertTrue(should_search_mem0_for_question("Can I report sick leave?"))
        self.assertFalse(should_search_mem0_for_question("What is the company leave policy?"))
        self.assertFalse(should_search_mem0_for_question("How do I report sick leave?"))

    def test_memory_api_daily_budget_is_per_employee_and_global(self) -> None:
        now = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
        with self.factory() as session:
            self.assertTrue(memory_api_budget_available(
                session, employee_id=self.employee_a_id, per_employee_limit=2, global_daily_limit=3, now=now
            ))
            record_memory_api_usage(session, employee_id=self.employee_a_id, operation="search", now=now)
            session.flush()
            self.assertTrue(memory_api_budget_available(
                session, employee_id=self.employee_a_id, per_employee_limit=2, global_daily_limit=3, now=now
            ))
            record_memory_api_usage(session, employee_id=self.employee_a_id, operation="write", now=now)
            record_memory_api_usage(session, employee_id=self.employee_b_id, operation="search", now=now)
            session.flush()
            self.assertFalse(memory_api_budget_available(
                session, employee_id=self.employee_a_id, per_employee_limit=2, global_daily_limit=3, now=now
            ))
            self.assertFalse(memory_api_budget_available(
                session, employee_id=self.employee_b_id, per_employee_limit=2, global_daily_limit=3, now=now
            ))

    def test_memory_configuration_defaults(self) -> None:
        settings = BackendSettings()
        self.assertEqual(settings.temporary_memory_default_days, 30)
        self.assertFalse(settings.memory_classifier_use_llm)
        self.assertFalse(settings.memory_context_allow_external_llm)
        self.assertEqual(settings.memory_api_daily_calls_per_employee_limit, 20)
        self.assertEqual(settings.memory_api_daily_calls_global_limit, 100)


    def test_temporary_memory_expiry_boundary_and_employee_scoped_cleanup(self) -> None:
        """Expired rows disappear at expires_at; cleanup only deletes the selected employee's rows."""
        service = TemporaryMemoryService(
            default_retention_days=30,
            default_top_k=5,
            cleanup_on_read=False,
        )
        created_at = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

        with self.factory() as session:
            alice_expiring = service.create_memory(
                session,
                employee_id=self.employee_a_id,
                memory_content="Alice's synthetic task reaches its exact expiry boundary.",
                memory_type="task",
                duration_days=1,
                now=created_at,
            )
            alice_future = service.create_memory(
                session,
                employee_id=self.employee_a_id,
                memory_content="Alice's separate synthetic task remains active.",
                memory_type="task",
                duration_days=2,
                now=created_at,
            )
            bob_expiring = service.create_memory(
                session,
                employee_id=self.employee_b_id,
                memory_content="Bob's synthetic task reaches its exact expiry boundary.",
                memory_type="task",
                duration_days=1,
                now=created_at,
            )
            session.commit()

            expiry = alice_expiring.expires_at
            self.assertEqual(expiry, bob_expiring.expires_at)

            # One microsecond before expiry, Alice's first task is still visible.
            before_expiry = service.list_memories(
                session,
                employee_id=self.employee_a_id,
                now=expiry - timedelta(microseconds=1),
            )
            before_ids = {item.id for item in before_expiry}
            self.assertIn(alice_expiring.id, before_ids)
            self.assertIn(alice_future.id, before_ids)

            # At the exact expiry boundary, reads exclude the row (expires_at must be > now).
            # Cleanup is disabled for this service instance so the test can prove the row
            # remains stored until the physical cleanup operation runs.
            at_expiry = service.list_memories(
                session,
                employee_id=self.employee_a_id,
                now=expiry,
            )
            at_expiry_ids = {item.id for item in at_expiry}
            self.assertNotIn(alice_expiring.id, at_expiry_ids)
            self.assertIn(alice_future.id, at_expiry_ids)
            self.assertEqual(
                session.query(TenantTemporaryMemory)
                .filter(TenantTemporaryMemory.id == uuid.UUID(alice_expiring.id))
                .count(),
                1,
            )

            # A's cleanup at expires_at deletes exactly A's expired row and leaves B's
            # equally-expired row untouched.
            deleted_alice = service.cleanup_expired_memories(
                session,
                employee_id=self.employee_a_id,
                now=expiry,
            )
            session.commit()
            self.assertEqual(deleted_alice, 1)
            self.assertEqual(
                session.query(TenantTemporaryMemory)
                .filter(TenantTemporaryMemory.id == uuid.UUID(alice_expiring.id))
                .count(),
                0,
            )
            self.assertEqual(
                session.query(TenantTemporaryMemory)
                .filter(TenantTemporaryMemory.id == uuid.UUID(alice_future.id))
                .count(),
                1,
            )
            self.assertEqual(
                session.query(TenantTemporaryMemory)
                .filter(TenantTemporaryMemory.id == uuid.UUID(bob_expiring.id))
                .count(),
                1,
            )

            # B's row is removed only when B's own tenant-scoped cleanup runs.
            deleted_bob = service.cleanup_expired_memories(
                session,
                employee_id=self.employee_b_id,
                now=expiry,
            )
            session.commit()
            self.assertEqual(deleted_bob, 1)
            self.assertEqual(
                session.query(TenantTemporaryMemory)
                .filter(TenantTemporaryMemory.id == uuid.UUID(bob_expiring.id))
                .count(),
                0,
            )


    def test_private_note_cleanup_exact_boundary_is_employee_scoped(self) -> None:
        service = TemporaryMemoryService(cleanup_on_read=False)
        now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        with self.factory() as session:
            expired_a = TenantPrivateConversationNote(
                employee_id=self.employee_a_id,
                note_content="Synthetic expired private note A.",
                created_at=now - timedelta(days=30),
            )
            recent_a = TenantPrivateConversationNote(
                employee_id=self.employee_a_id,
                note_content="Synthetic recent private note A.",
                created_at=now - timedelta(days=30) + timedelta(microseconds=1),
            )
            expired_b = TenantPrivateConversationNote(
                employee_id=self.employee_b_id,
                note_content="Synthetic expired private note B.",
                created_at=now - timedelta(days=31),
            )
            session.add_all([expired_a, recent_a, expired_b])
            session.commit()

            deleted = service.cleanup_expired_memories(
                session, employee_id=self.employee_a_id, now=now
            )
            session.commit()

            self.assertEqual(deleted, 1)
            self.assertIsNone(
                session.get(TenantPrivateConversationNote, expired_a.id)
            )
            self.assertIsNotNone(
                session.get(TenantPrivateConversationNote, recent_a.id)
            )
            self.assertIsNotNone(
                session.get(TenantPrivateConversationNote, expired_b.id)
            )


    def test_explicit_expired_memory_history_is_not_cleaned_on_read(self) -> None:
        service = TemporaryMemoryService(cleanup_on_read=True)
        now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        with self.factory() as session:
            expired = TenantTemporaryMemory(
                employee_id=self.employee_a_id,
                memory_content="Synthetic expired task retained for history inspection.",
                memory_type="task",
                created_at=now - timedelta(days=31),
                updated_at=now - timedelta(days=31),
                expires_at=now,
                status="active",
            )
            session.add(expired)
            session.commit()
            expired_id = expired.id

            history = service.list_memories(
                session,
                employee_id=self.employee_a_id,
                include_expired=True,
                now=now,
            )
            self.assertIn(str(expired_id), {item.id for item in history})
            self.assertIsNotNone(session.get(TenantTemporaryMemory, expired_id))

            active_only = service.list_memories(
                session,
                employee_id=self.employee_a_id,
                include_expired=False,
                now=now,
            )
            self.assertNotIn(str(expired_id), {item.id for item in active_only})
            self.assertIsNone(session.get(TenantTemporaryMemory, expired_id))


    def test_private_note_storage_rejects_secrets_and_caps_content(self) -> None:
        service = TemporaryMemoryService(cleanup_on_read=False)
        now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
        with self.factory() as session:
            service.record_private_conversation_note(
                session,
                employee_id=self.employee_a_id,
                note_content="password: SyntheticSecretValue123!",
                now=now,
            )
            self.assertEqual(session.query(TenantPrivateConversationNote).count(), 0)

            service.record_private_conversation_note(
                session,
                employee_id=self.employee_a_id,
                note_content="x" * 2500,
                now=now,
            )
            session.flush()
            notes = session.query(TenantPrivateConversationNote).all()
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0].employee_id, self.employee_a_id)
            self.assertEqual(len(notes[0].note_content), 2000)
            self.assertEqual(notes[0].created_at.replace(tzinfo=timezone.utc), now)


if __name__ == "__main__":
    unittest.main()
