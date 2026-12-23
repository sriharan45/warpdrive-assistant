"""Phase 38 tests for local-only tenant employee memory and external prompt isolation."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from backend.config import BackendSettings
from backend.local_memory_service import LocalTenantEmployeeMemoryService
from backend.llm_provider import LLMGenerationResult
from backend.memory_classifier import MemoryClassifier
from backend.memory_budget import memory_api_budget_available, record_memory_api_usage
from backend.memory_service import MemoryItem, is_personal_memory_recall_question
from backend.models import UsageEvent, User
from backend.rag_answer import run_rag_answer_pipeline
from backend.tenant_migrations import (
    LATEST_TENANT_SCHEMA_VERSION,
    apply_tenant_migrations,
)
from backend.tenant_models import TenantPermanentMemory, TenantSchemaMigration
from backend.tenant_router import TenantClientManager


class _ExternalAnswerModel:
    provider_name = "gemini"
    model_name = "gemini-3.5-flash-lite"
    is_external = True
    max_context_tokens = 100_000

    def __init__(self) -> None:
        self.requests = []

    def generate_answer(self, request):
        self.requests.append(request)
        return LLMGenerationResult(
            answer_text="Please follow the policy excerpt provided.",
            provider_name=self.provider_name,
            model_name=self.model_name,
            input_tokens=20,
            output_tokens=10,
            latency_ms=1,
            finish_reason="stop",
            is_external=True,
            context_truncated=False,
        )


class _LocalRecallMemory:
    def search_memories(self, **kwargs):
        return [
            MemoryItem(
                id="local-role-fact",
                memory="I work as a Technical Specialist.",
                score=1.0,
                recorded_date="2026-12-17",
            )
        ]


class _LocalRecallTemporaryMemory:
    def search_relevant_memories(self, *args, **kwargs):
        return []


class TestPhase38LocalEmployeeMemory(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.urls = [
            f"sqlite:///{(Path(self.tmp.name) / 'employee_a.sqlite').as_posix()}",
            f"sqlite:///{(Path(self.tmp.name) / 'employee_b.sqlite').as_posix()}",
        ]
        self.engines = [create_engine(url, future=True) for url in self.urls]
        self.factories = []
        for url, engine in zip(self.urls, self.engines):
            apply_tenant_migrations(url, engine=engine)
            self.factories.append(
                sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
            )
        self.employee_a = uuid.uuid4()
        self.employee_b = uuid.uuid4()
        self.service_a = LocalTenantEmployeeMemoryService(session_factory=self.factories[0])
        self.service_b = LocalTenantEmployeeMemoryService(session_factory=self.factories[1])

    def tearDown(self) -> None:
        for engine in self.engines:
            engine.dispose()
        self.tmp.cleanup()

    def test_router_builds_local_service_without_any_gemini_key(self) -> None:
        settings = BackendSettings(memory_enabled=True, gemini_api_key=None)
        manager = TenantClientManager(settings=settings)
        service = manager._build_memory_service(
            self.urls[0],
            str(self.employee_a),
            self.factories[0],
        )
        self.assertIsInstance(service, LocalTenantEmployeeMemoryService)
        self.assertIsNone(
            TenantClientManager(settings=BackendSettings(memory_enabled=False))._build_memory_service(
                self.urls[0],
                str(self.employee_a),
                self.factories[0],
            )
        )

    def test_tenant_migration_adds_local_permanent_memory_table(self) -> None:
        with self.engines[0].connect() as conn:
            names = set(inspect(conn).get_table_names())
            versions = set(conn.execute(select(TenantSchemaMigration.version)).scalars().all())
        self.assertIn("tenant_permanent_memories", names)
        self.assertIn("0004_tenant_local_permanent_memory", versions)
        self.assertEqual(LATEST_TENANT_SCHEMA_VERSION, "0004_tenant_local_permanent_memory")

    def test_upgrades_existing_0003_tenant_without_touching_other_rows(self) -> None:
        url = f"sqlite:///{(Path(self.tmp.name) / 'old_0003.sqlite').as_posix()}"
        engine = create_engine(url, future=True)
        try:
            with engine.begin() as conn:
                TenantSchemaMigration.__table__.create(conn, checkfirst=True)
                conn.execute(
                    TenantSchemaMigration.__table__.insert(),
                    [
                        {"version": "0001_tenant_initial"},
                        {"version": "0002_tenant_private_context"},
                        {"version": "0003_tenant_full_chat_history"},
                    ],
                )
            self.assertNotIn("tenant_permanent_memories", inspect(engine).get_table_names())
            version = apply_tenant_migrations(url, engine=engine)
            self.assertEqual(version, "0004_tenant_local_permanent_memory")
            self.assertIn("tenant_permanent_memories", inspect(engine).get_table_names())
            with engine.connect() as conn:
                versions = set(conn.execute(select(TenantSchemaMigration.version)).scalars().all())
            self.assertEqual(
                versions,
                {
                    "0001_tenant_initial",
                    "0002_tenant_private_context",
                    "0003_tenant_full_chat_history",
                    "0004_tenant_local_permanent_memory",
                },
            )
        finally:
            engine.dispose()

    def test_classifier_can_extract_profile_facts_without_gemini(self) -> None:
        classifier = MemoryClassifier(gemini_api_key="must-not-be-used")
        with patch.object(classifier, "_call_gemini_json", side_effect=AssertionError("network call")) as call:
            result = classifier.classify(
                "I now work as a Principal Engineer.",
                current_date_iso="2026-12-17",
                use_llm=False,
            )
        call.assert_not_called()
        self.assertEqual(result.classification, "PERMANENT")
        self.assertEqual(result.permanent_facts, ["I now work as a Principal Engineer."])
        self.assertFalse(result.llm_attempted)

    def test_deterministic_fallback_splits_employer_location_and_symptoms(self) -> None:
        classifier = MemoryClassifier()

        profile = classifier.classify(
            "I am currently living in Bangalore, and working in WarpDrive Tech Works",
            current_date_iso="2026-12-23",
            use_llm=False,
        )
        self.assertEqual(profile.classification, "PERMANENT")
        self.assertEqual(
            profile.permanent_facts,
            ["I am based in Bangalore.", "I work at WarpDrive Tech Works."],
        )

        symptom = classifier.classify(
            "I have a stomach upset today.",
            current_date_iso="2026-12-23",
            use_llm=False,
        )
        self.assertEqual(symptom.classification, "TEMPORARY")
        self.assertEqual(len(symptom.temporary_items), 1)
        self.assertEqual(symptom.temporary_items[0].memory_type, "event")
        self.assertEqual(symptom.temporary_items[0].content, "I have a stomach upset today.")

        greeting = classifier.classify(
            "Hey bro, good morning!",
            current_date_iso="2026-12-23",
            use_llm=False,
        )
        self.assertEqual(greeting.classification, "NONE")

    def test_llm_classifies_greetings_profile_and_temporary_context(self) -> None:
        calls: list[str] = []

        def classify_json(_system_prompt: str, user_prompt: str) -> str:
            calls.append(user_prompt)
            if "I am currently living in Bangalore" in user_prompt:
                return (
                    '{"classification":"PERMANENT",'
                    '"permanent_facts":["I am currently living in Bangalore.",'
                    '"I work at WarpDrive Tech Works."],"temporary_items":[]}'
                )
            if "stomach upset" in user_prompt:
                return (
                    '{"classification":"TEMPORARY","permanent_facts":[],'
                    '"temporary_items":[{"content":"I have a stomach upset today.",'
                    '"memory_type":"event","action":"create","event_date":null,"duration_days":null}]}'
                )
            return '{"classification":"NONE","permanent_facts":[],"temporary_items":[]}'

        classifier = MemoryClassifier(json_caller=classify_json)

        greeting = classifier.classify(
            "Hey bro, good morning!",
            current_date_iso="2026-12-23",
            use_llm=True,
        )
        self.assertEqual(greeting.classification, "NONE")
        self.assertTrue(greeting.used_llm)
        self.assertTrue(greeting.llm_attempted)

        profile = classifier.classify(
            "I am currently living in Bangalore, and working in WarpDrive Tech Works",
            current_date_iso="2026-12-23",
            use_llm=True,
        )
        self.assertEqual(profile.classification, "PERMANENT")
        self.assertEqual(
            profile.permanent_facts,
            ["I am currently living in Bangalore.", "I work at WarpDrive Tech Works."],
        )

        for fact in profile.permanent_facts:
            self.service_a.add_user_memories(
                employee_id=str(self.employee_a),
                user_message=fact,
                current_date_iso="2026-12-23",
                conversation_id=str(uuid.uuid4()),
                infer=False,
                skip_prefilter=True,
            )

        saved = self.service_a.search_memories(
            employee_id=str(self.employee_a),
            query="Hey bro, can you say about me?",
            limit=15,
        )
        saved_text = {item.memory for item in saved}
        self.assertEqual(saved_text, set(profile.permanent_facts))

        recalled = run_rag_answer_pipeline(
            session=None,
            question="Hey bro, can you say about me?",
            embedding_provider=object(),
            llm_provider=_ExternalAnswerModel(),
            history=[],
            memory_service=self.service_a,
            temporary_memory_service=None,
            employee_id=str(self.employee_a),
            employee_display_name="Sriharan S A",
            current_date_iso="2026-12-23",
        )
        self.assertIn("**Your current location:** Bangalore", recalled.answer_text)
        self.assertIn("**Your employer:** WarpDrive Tech Works", recalled.answer_text)
        self.assertEqual(recalled.provider_name, "local_employee_memory")
        self.assertEqual(len(calls), 2)

        temporary = classifier.classify(
            "I have a stomach upset today.",
            current_date_iso="2026-12-23",
            use_llm=True,
        )
        self.assertEqual(temporary.classification, "TEMPORARY")
        self.assertEqual(len(temporary.temporary_items), 1)
        self.assertEqual(temporary.temporary_items[0].memory_type, "event")
        self.assertEqual(
            temporary.temporary_items[0].content,
            "I have a stomach upset today.",
        )

    def test_age_and_dob_commands_are_normalized_for_profile_recall(self) -> None:
        classifier = MemoryClassifier()
        age = classifier.classify(
            "my age is 22 remember that permanently",
            current_date_iso="2026-12-22",
            use_llm=False,
        )
        self.assertEqual(age.classification, "PERMANENT")
        self.assertEqual(age.permanent_facts, ["My age is 22."])

        dob = classifier.classify(
            "remember my date of birth as 4 August 2004 permanently",
            current_date_iso="2026-12-22",
            use_llm=False,
        )
        self.assertEqual(dob.classification, "PERMANENT")
        self.assertEqual(dob.permanent_facts, ["My date of birth is 4 August 2004."])
        self.assertTrue(is_personal_memory_recall_question("What is my age?"))
        self.assertTrue(is_personal_memory_recall_question("What is my date of birth?"))

        self.service_a.add_permanent_memory_explicit(
            employee_id=str(self.employee_a),
            content=age.permanent_facts[0],
            current_date_iso="2026-12-22",
        )
        self.service_a.add_permanent_memory_explicit(
            employee_id=str(self.employee_a),
            content=dob.permanent_facts[0],
            current_date_iso="2026-12-22",
        )
        combined_profile = self.service_a.search_memories(
            employee_id=str(self.employee_a),
            query="Hii, what is my name and age?",
        )
        self.assertEqual({item.memory for item in combined_profile}, set(dob.permanent_facts + age.permanent_facts))

        result = run_rag_answer_pipeline(
            session=None,
            question="Hii, what is my name and age?",
            embedding_provider=object(),
            llm_provider=_ExternalAnswerModel(),
            history=[],
            memory_service=self.service_a,
            temporary_memory_service=None,
            employee_id=str(self.employee_a),
            employee_display_name="Sriharan S A",
            current_date_iso="2026-12-22",
        )
        self.assertIn("**Your name:** Sriharan S A", result.answer_text)
        self.assertNotIn("Your date of birth", result.answer_text)
        self.assertIn("**Your age:** 22 years", result.answer_text)
        self.assertNotIn("Saved profile facts", result.answer_text)
        self.assertEqual(result.provider_name, "local_employee_memory")
        self.assertEqual(result.finish_reason, "local_memory_recall")

    def test_natural_remember_profile_command_is_saved_and_recalled_in_new_chat(self) -> None:
        classifier = MemoryClassifier()
        classified = classifier.classify(
            "From now on, remember my name as Sriharan",
            current_date_iso="2026-12-22",
            use_llm=False,
        )
        self.assertEqual(classified.classification, "PERMANENT")
        self.assertEqual(classified.permanent_facts, ["My name is Sriharan."])
        alternate = classifier.classify(
            "remember my name as permanent, my name is sriharan",
            current_date_iso="2026-12-22",
            use_llm=False,
        )
        self.assertEqual(alternate.classification, "PERMANENT")
        self.assertEqual(alternate.permanent_facts, ["My name is sriharan."])

        self.service_a.add_user_memories(
            employee_id=str(self.employee_a),
            user_message=classified.permanent_facts[0],
            current_date_iso="2026-12-22",
            conversation_id=str(uuid.uuid4()),
            skip_prefilter=True,
        )

        # An empty history represents a brand-new conversation. Recall must come from
        # the same employee's tenant database, not from the previous chat transcript.
        llm = _ExternalAnswerModel()
        recalled = run_rag_answer_pipeline(
            session=None,
            question="What is my name?",
            embedding_provider=object(),
            llm_provider=llm,
            history=[],
            memory_service=self.service_a,
            temporary_memory_service=None,
            employee_id=str(self.employee_a),
            current_date_iso="2026-12-22",
        )
        self.assertIn("Sriharan", recalled.answer_text)
        self.assertEqual(recalled.provider_name, "local_employee_memory")
        self.assertEqual(recalled.model_name, "local_keyword_recall")
        self.assertEqual(recalled.finish_reason, "local_memory_recall")
        self.assertEqual(llm.requests, [])

    def test_profile_facts_are_upserted_by_category(self) -> None:
        self.service_a.add_user_memories(
            employee_id=str(self.employee_a),
            user_message="My role is Technical Specialist.",
            current_date_iso="2026-12-17",
            skip_prefilter=True,
        )
        self.service_a.add_user_memories(
            employee_id=str(self.employee_a),
            user_message="My role is Prompt Engineer.",
            current_date_iso="2026-12-18",
            skip_prefilter=True,
        )
        listed = self.service_a.list_permanent_memories(employee_id=str(self.employee_a))
        roles = [item for item in listed if "role" in item.memory.lower()]
        self.assertEqual(len(roles), 1)
        self.assertEqual(roles[0].memory, "My role is Prompt Engineer.")

    def test_keyword_search_and_broad_personal_recall(self) -> None:
        self.service_a.add_user_memories(
            employee_id=str(self.employee_a),
            user_message="I prefer afternoon standups and short written updates.",
            current_date_iso="2026-12-17",
            skip_prefilter=True,
        )
        self.service_a.add_user_memories(
            employee_id=str(self.employee_a),
            user_message="My team is the Nexus AI team.",
            current_date_iso="2026-12-17",
            skip_prefilter=True,
        )
        targeted = self.service_a.search_memories(
            employee_id=str(self.employee_a),
            query="Do I prefer afternoon standups?",
        )
        self.assertEqual(len(targeted), 1)
        self.assertIn("afternoon standups", targeted[0].memory)

        preferences = self.service_a.search_memories(
            employee_id=str(self.employee_a),
            query="What are my preferences?",
        )
        self.assertEqual(len(preferences), 1)
        self.assertIn("afternoon standups", preferences[0].memory)

        broad = self.service_a.search_memories(
            employee_id=str(self.employee_a),
            query="What did I tell you earlier?",
        )
        self.assertEqual(len(broad), 2)

    def test_each_employee_database_is_physically_isolated(self) -> None:
        self.service_a.add_user_memories(
            employee_id=str(self.employee_a),
            user_message="I am working on the Nexus AI assistant project.",
            current_date_iso="2026-12-17",
            skip_prefilter=True,
        )
        self.assertEqual(len(self.service_a.list_permanent_memories(employee_id=str(self.employee_a))), 1)
        self.assertEqual(self.service_b.list_permanent_memories(employee_id=str(self.employee_b)), [])
        with self.factories[1]() as session:
            self.assertEqual(session.query(TenantPermanentMemory).count(), 0)

    def test_secret_values_are_never_saved(self) -> None:
        with self.assertRaises(ValueError):
            self.service_a.add_permanent_memory_explicit(
                employee_id=str(self.employee_a),
                content="My API key is AIza12345678901234567890",
            )
        self.assertEqual(self.service_a.list_permanent_memories(employee_id=str(self.employee_a)), [])

    def test_explicit_memory_crud_is_employee_scoped(self) -> None:
        created = self.service_a.add_permanent_memory_explicit(
            employee_id=str(self.employee_a),
            content="I enjoy concise technical explanations.",
            current_date_iso="2026-12-17",
        )
        self.assertIsNotNone(created)
        self.assertIsNone(
            self.service_b.get_permanent_memory(
                employee_id=str(self.employee_b),
                memory_id=created.id,
            )
        )
        updated = self.service_a.update_permanent_memory(
            employee_id=str(self.employee_a),
            memory_id=created.id,
            text="I prefer concise technical explanations.",
        )
        self.assertEqual(updated.memory, "I prefer concise technical explanations.")
        self.assertTrue(
            self.service_a.delete_permanent_memory(
                employee_id=str(self.employee_a),
                memory_id=created.id,
            )
        )
        self.assertFalse(
            self.service_a.delete_permanent_memory(
                employee_id=str(self.employee_a),
                memory_id=created.id,
            )
        )

    def test_memory_usage_telemetry_labels_local_operations_and_counts_legacy_rows(self) -> None:
        engine = create_engine("sqlite://", future=True)
        try:
            User.__table__.create(engine)
            UsageEvent.__table__.create(engine)
            factory = sessionmaker(bind=engine, expire_on_commit=False)
            employee_id = uuid.uuid4()
            with factory() as session:
                session.add(
                    User(
                        id=employee_id,
                        email="phase38-budget@example.invalid",
                        password_hash="synthetic-test-only",
                        full_name="Phase38 Budget Test",
                        role="employee",
                    )
                )
                session.commit()

                record_memory_api_usage(
                    session,
                    employee_id=employee_id,
                    operation="write",
                    status="success",
                )
                session.flush()
                local_event = session.scalar(
                    select(UsageEvent).where(UsageEvent.employee_id == employee_id)
                )
                self.assertIsNotNone(local_event)
                self.assertEqual(local_event.provider, "local_memory")
                self.assertEqual(local_event.model_name, "memory:write")
                self.assertTrue(
                    memory_api_budget_available(
                        session,
                        employee_id=employee_id,
                        per_employee_limit=2,
                        global_daily_limit=5,
                    )
                )

                # Existing memory:* rows recorded by earlier builds remain included in the budget.
                session.add(
                    UsageEvent(
                        employee_id=employee_id,
                        conversation_id=None,
                        message_id=None,
                        provider="gemini",
                        model_name="memory:legacy",
                        input_tokens=None,
                        output_tokens=None,
                        latency_ms=0,
                        status="success",
                    )
                )
                session.commit()
                self.assertFalse(
                    memory_api_budget_available(
                        session,
                        employee_id=employee_id,
                        per_employee_limit=2,
                        global_daily_limit=5,
                    )
                )
        finally:
            engine.dispose()

    def test_external_model_direct_recall_is_answered_locally_without_embedding_or_llm(self) -> None:
        llm = _ExternalAnswerModel()
        with patch(
            "backend.rag_answer.VectorRetriever.retrieve",
            side_effect=AssertionError("Direct employee-memory recall must not call the embedding provider."),
        ):
            result = run_rag_answer_pipeline(
                session=None,
                question="What is my role?",
                embedding_provider=object(),
                llm_provider=llm,
                history=[],
                memory_service=_LocalRecallMemory(),
                temporary_memory_service=_LocalRecallTemporaryMemory(),
                tenant_session=object(),
                employee_id=str(self.employee_a),
                current_date_iso="2026-12-17",
            )
        self.assertIn("Technical Specialist", result.answer_text)
        self.assertEqual(result.provider_name, "local_employee_memory")
        self.assertEqual(result.model_name, "local_keyword_recall")
        self.assertEqual(result.finish_reason, "local_memory_recall")
        self.assertEqual(llm.requests, [])
        self.assertIn("**Your role:** Technical Specialist", result.answer_text)
        self.assertNotIn(r"\n", result.answer_text)

    def test_external_model_does_not_receive_stored_memory_context_by_default(self) -> None:
        llm = _ExternalAnswerModel()
        built_context = SimpleNamespace(
            has_evidence=True,
            context_text="<retrieved_documents>approved remote-work policy</retrieved_documents>",
            citations=[],
            included_chunks=[],
            context_truncated=False,
        )
        temporary = SimpleNamespace(memory_content="I plan to take leave next Friday.")
        with (
            patch("backend.rag_answer.VectorRetriever.retrieve", return_value=[]),
            patch("backend.rag_answer.build_rag_context", return_value=built_context),
        ):
            run_rag_answer_pipeline(
                session=None,
                question="What does the remote-work policy say?",
                embedding_provider=object(),
                llm_provider=llm,
                history=[],
                memory_service=_LocalRecallMemory(),
                temporary_memory_service=SimpleNamespace(
                    search_relevant_memories=lambda *args, **kwargs: [temporary]
                ),
                tenant_session=object(),
                employee_id=str(self.employee_a),
                current_date_iso="2026-12-17",
                memory_context_allow_external_llm=False,
            )

        self.assertEqual(len(llm.requests), 1)
        self.assertEqual(llm.requests[0].memory_context, "")
        self.assertEqual(llm.requests[0].temporary_memory_context, "")



if __name__ == "__main__":
    unittest.main()
