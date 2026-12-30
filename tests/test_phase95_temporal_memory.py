"""Phase 95: Temporal Memory Awareness, IST Timezone & Stale Plan Regression Suite."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.database import create_db_engine, create_session_factory
from backend.embeddings import DeterministicHashEmbeddingProvider
from backend.memory_classifier import MemoryClassifier
from backend.memory_service import IST_TIMEZONE, resolve_current_date_iso
from backend.models import Base
from backend.rag_answer import run_rag_answer_pipeline
from backend.temporary_memory_service import (
    TemporaryMemoryService,
    extract_explicit_event_date,
    format_temporary_memories_for_prompt,
    resolve_temporary_memory_presentation,
)
from backend.tenant_models import TenantBase, TenantTemporaryMemory


class TestPhase95TemporalMemoryAwareness(unittest.TestCase):
    def setUp(self) -> None:
        self.control_engine = create_db_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.control_engine)
        self.control_factory: sessionmaker = create_session_factory(self.control_engine)
        self.engine = create_db_engine("sqlite:///:memory:")
        TenantBase.metadata.create_all(self.engine)
        self.factory: sessionmaker = create_session_factory(self.engine)
        self.temp_svc = TemporaryMemoryService(default_retention_days=30, default_top_k=5)
        self.emp_id = "11111111-1111-1111-1111-111111111111"
        self.other_emp_id = "22222222-2222-2222-2222-222222222222"

    def tearDown(self) -> None:
        self.engine.dispose()
        self.control_engine.dispose()

    def test_01_ist_timezone_boundary_and_explicit_date_parsing(self) -> None:
        # 2026-12-29 19:30 UTC is already 2026-12-30 01:00 IST
        utc_evening = datetime(2026, 12, 29, 19, 30, 0, tzinfo=timezone.utc)
        self.assertEqual(resolve_current_date_iso(utc_evening), "2026-12-30")
        self.assertEqual(utc_evening.astimezone(IST_TIMEZONE).date().isoformat(), "2026-12-30")

        self.assertEqual(
            extract_explicit_event_date("Take leave on Monday 28 December 2026").isoformat(),
            "2026-12-28",
        )
        self.assertEqual(
            extract_explicit_event_date("Submit report by December 28, 2026").isoformat(),
            "2026-12-28",
        )
        self.assertEqual(
            extract_explicit_event_date("Finish audit by 2026-12-31").isoformat(),
            "2026-12-31",
        )

    def test_02_past_leave_plan_and_active_task_queried_on_later_date(self) -> None:
        created = datetime(2026, 12, 26, 9, 0, 0, tzinfo=timezone.utc)
        with self.factory() as s:
            leave_plan = self.temp_svc.create_memory(
                s,
                employee_id=self.emp_id,
                memory_content="Take leave on Monday 28 December 2026",
                memory_type="plan",
                event_at=datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc),
                now=created,
            )
            active_task = self.temp_svc.create_memory(
                s,
                employee_id=self.emp_id,
                memory_content="Complete the employee dashboard and finish its API integration",
                memory_type="task",
                event_at=None,
                now=created,
            )
            s.commit()

            # Presentation state on 2026-12-30 leaves persisted status untouched
            state_leave, parsed_dt = resolve_temporary_memory_presentation(leave_plan, reference_date_iso="2026-12-30")
            self.assertEqual(state_leave, "past_event")
            self.assertEqual(parsed_dt.isoformat(), "2026-12-28")
            self.assertEqual(leave_plan.status, "active")

            state_task, _ = resolve_temporary_memory_presentation(active_task, reference_date_iso="2026-12-30")
            self.assertEqual(state_task, "active")

            # Querying via RAG pipeline local memory recall on 2026-12-30
            with self.control_factory() as ctrl:
                res = run_rag_answer_pipeline(
                    session=ctrl,
                    question="What are my plans and pending work?",
                    embedding_provider=DeterministicHashEmbeddingProvider(),
                    llm_provider=None,
                    history=[],
                    temporary_memory_service=self.temp_svc,
                    tenant_session=s,
                    employee_id=self.emp_id,
                    current_date_iso="2026-12-30",
                )
            ans = res.answer_text
            self.assertIn("Monday, 28 December 2026", ans)
            self.assertIn("past plan", ans.lower())
            self.assertIn("cannot confirm whether you actually took the leave", ans.lower())
            self.assertIn("Complete the employee dashboard and finish its API integration", ans)
            self.assertEqual(res.citations, [])

            # Persisted DB row must remain 'active' and unmodified
            refreshed = self.temp_svc.get_memory(s, employee_id=self.emp_id, memory_id=leave_plan.id)
            assert refreshed is not None
            self.assertEqual(refreshed.status, "active")
            self.assertEqual(refreshed.memory_content, "Take leave on Monday 28 December 2026")

    def test_03_future_event_remains_upcoming_and_past_task_deadline_is_overdue_not_completed(self) -> None:
        created = datetime(2026, 12, 26, 9, 0, 0, tzinfo=timezone.utc)
        with self.factory() as s:
            future_plan = self.temp_svc.create_memory(
                s,
                employee_id=self.emp_id,
                memory_content="Take leave on Saturday 02 January 2027",
                memory_type="plan",
                event_at=datetime(2027, 1, 2, 12, 0, 0, tzinfo=timezone.utc),
                now=created,
            )
            overdue_task = self.temp_svc.create_memory(
                s,
                employee_id=self.emp_id,
                memory_content="Submit Q4 security audit checklist",
                memory_type="task",
                event_at=datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc),
                now=created,
            )
            s.commit()

            s_future, _ = resolve_temporary_memory_presentation(future_plan, reference_date_iso="2026-12-30")
            s_overdue, _ = resolve_temporary_memory_presentation(overdue_task, reference_date_iso="2026-12-30")
            self.assertEqual(s_future, "active")
            self.assertEqual(s_overdue, "overdue")

            with self.control_factory() as ctrl:
                res = run_rag_answer_pipeline(
                    session=ctrl,
                    question="What are my plans and pending work?",
                    embedding_provider=DeterministicHashEmbeddingProvider(),
                    llm_provider=None,
                    history=[],
                    temporary_memory_service=self.temp_svc,
                    tenant_session=s,
                    employee_id=self.emp_id,
                    current_date_iso="2026-12-30",
                )
            self.assertIn("Active (Plan)", res.answer_text)
            self.assertIn("Saturday, 02 January 2027", res.answer_text)
            self.assertIn("overdue", res.answer_text.lower())
            self.assertIn("don't have confirmation that it has been completed", res.answer_text.lower())

            # Prompt context formatter also surfaces presentation_state cleanly
            prompt_block = format_temporary_memories_for_prompt([future_plan, overdue_task], current_date_iso="2026-12-30")
            self.assertIn("presentation_state=active", prompt_block)
            self.assertIn("presentation_state=overdue", prompt_block)
            self.assertIn("reference_date_ist=2026-12-30", prompt_block)

    def test_04_explicit_task_completion_leave_taken_and_leave_cancelled_updates(self) -> None:
        classifier = MemoryClassifier()
        created = datetime(2026, 12, 26, 9, 0, 0, tzinfo=timezone.utc)
        with self.factory() as s:
            task_item = self.temp_svc.create_memory(
                s,
                employee_id=self.emp_id,
                memory_content="Finish employee dashboard API integration",
                memory_type="task",
                event_at=datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc),
                now=created,
            )
            leave_taken_plan = self.temp_svc.create_memory(
                s,
                employee_id=self.emp_id,
                memory_content="Take leave on Monday 28 December 2026",
                memory_type="plan",
                event_at=datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc),
                now=created,
            )
            leave_cancel_plan = self.temp_svc.create_memory(
                s,
                employee_id=self.emp_id,
                memory_content="Take trip leave on Friday 02 January 2027",
                memory_type="plan",
                event_at=datetime(2027, 1, 2, 12, 0, 0, tzinfo=timezone.utc),
                now=created,
            )
            # Isolated other employee's plan must never be affected
            other_plan = self.temp_svc.create_memory(
                s,
                employee_id=self.other_emp_id,
                memory_content="Take leave on Monday 28 December 2026",
                memory_type="plan",
                event_at=datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc),
                now=created,
            )
            s.commit()

            # 1. Confirm task completion
            cls_task = classifier.classify("I completed the employee dashboard API integration", current_date_iso="2026-12-30", use_llm=False)
            self.assertEqual(cls_task.temporary_items[0].action, "complete")
            self.temp_svc.apply_task_status_update(
                s,
                employee_id=self.emp_id,
                query_text=cls_task.temporary_items[0].content,
                target_status="completed",
            )

            # 2. Confirm leave taken
            cls_leave = classifier.classify("I took the leave on Monday 28 December 2026", current_date_iso="2026-12-30", use_llm=False)
            self.assertEqual(cls_leave.temporary_items[0].action, "complete")
            self.temp_svc.apply_task_status_update(
                s,
                employee_id=self.emp_id,
                query_text=cls_leave.temporary_items[0].content,
                target_status="completed",
            )

            # 3. Confirm leave cancelled
            cls_cancel = classifier.classify("I cancelled my trip leave on 02 January 2027", current_date_iso="2026-12-30", use_llm=False)
            self.assertEqual(cls_cancel.temporary_items[0].action, "cancel")
            self.temp_svc.apply_task_status_update(
                s,
                employee_id=self.emp_id,
                query_text=cls_cancel.temporary_items[0].content,
                target_status="cancelled",
            )
            s.commit()

            self.assertEqual(self.temp_svc.get_memory(s, employee_id=self.emp_id, memory_id=task_item.id).status, "completed")
            self.assertEqual(self.temp_svc.get_memory(s, employee_id=self.emp_id, memory_id=leave_taken_plan.id).status, "completed")
            self.assertEqual(self.temp_svc.get_memory(s, employee_id=self.emp_id, memory_id=leave_cancel_plan.id).status, "cancelled")
            self.assertEqual(self.temp_svc.get_memory(s, employee_id=self.other_emp_id, memory_id=other_plan.id).status, "active")

            # Verify 30-day retention cap remains strictly enforced
            self.assertLessEqual((leave_taken_plan.expires_at - leave_taken_plan.created_at), timedelta(days=30, seconds=1))


if __name__ == "__main__":
    unittest.main()
