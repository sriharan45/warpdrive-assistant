"""Phase 51 offline RAG retrieval quality, intent-aware enrichment, and regression suite."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import sys
import tempfile
import unittest
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app
from backend.config import BackendSettings
from backend.database import create_db_engine, create_session_factory
from backend.embeddings import (
    EMBEDDING_DIM,
    DeterministicHashEmbeddingProvider,
    EmbeddingResult,
    l2_normalize,
)
from backend.llm_provider import ConversationTurn, LLMGenerationRequest, LLMGenerationResult
from backend.models import Document, DocumentChunk, User
from backend.rag_answer import (
    NO_EVIDENCE_RESPONSE,
    _build_retrieval_query,
    _classify_leave_query_intents,
    _enrich_leave_policy_query,
    _enrich_leave_policy_query_with_meta,
    run_rag_answer_pipeline,
)
from backend.rag_context import RetrievedChunk, build_rag_context
from backend.retrieval import VectorRetriever
from backend.security import hash_password
from backend.storage import build_safe_storage_key
from tests.tenant_test_helpers import TEST_TENANT_ENCRYPTION_KEY, seed_test_tenant_databases


_EVAL_CORPUS: list[tuple[str, str, str, str]] = [
    (
        "pto_balance",
        "Employee Leave Policy",
        "1. Annual PTO",
        "1. Annual Paid Time Off (PTO): Full-time employees accrue 18 PTO days per calendar year "
        "(1.5 days per month). Up to 5 unused PTO days carry over through March 31.",
    ),
    (
        "leave_notice",
        "Employee Leave Policy",
        "2. Planned Leave Notice",
        "2. Planned Leave Notice: Employees must notify teammates and the client at least four times "
        "the number of leave days in advance before any planned absence.",
    ),
    (
        "leave_apply",
        "Employee Leave Policy",
        "3. Leave Application",
        "3. Submitting Leave Requests: Submit planned leave requests through the Scotty app under "
        "Leave Portal -> Apply Leave to start the approval workflow.",
    ),
    (
        "sick_leave",
        "Employee Leave Policy",
        "4. Sick Leave",
        "4. Sick Leave: Employees receive 10 paid sick days annually. A medical certificate from a "
        "licensed physician is required for absences exceeding 3 consecutive working days.",
    ),
    (
        "attendance",
        "Attendance & Working Hours Policy",
        "Hours and Absence Reporting",
        "Standard office hours run 9:00 AM to 6:30 PM IST Monday through Friday. Saturday and Sunday "
        "are weekly holidays. For unplanned illness or emergency, notify your direct manager in the "
        "HR Portal and log sick leave before 10:00 AM.",
    ),
    (
        "wfh",
        "Work-From-Home Policy",
        "Hybrid Schedule",
        "Work-From-Home (WFH) & Hybrid Schedule: Employees work on-site Tuesday, Wednesday, and "
        "Thursday, and work remotely Monday and Friday. Up to 10 consecutive remote days require "
        "manager pre-approval.",
    ),
    (
        "expense",
        "Expense Reimbursement Policy",
        "Travel & Internet",
        "Expense Reimbursement: Approved business travel meals are reimbursed up to $75 per day with "
        "itemized receipts uploaded in Expensify within 14 calendar days. Home internet stipend is "
        "$50 per month.",
    ),
    (
        "onboarding",
        "New Hire Onboarding Guide",
        "First Week",
        "Onboarding & Probation: New hires must finish mandatory security training and laptop "
        "enrollment within 7 calendar days of start date. Probation lasts 90 days.",
    ),
    (
        "it_security",
        "IT Security Standards",
        "Access & Devices",
        "IT Security Policy: Employee passwords require at least 12 characters with MFA enabled. "
        "Corporate VPN is mandatory on public Wi-Fi. Report lost laptops within 1 hour.",
    ),
]


@dataclass(frozen=True)
class EvalCase:
    category: str
    question: str
    expected_keys: frozenset[str]
    answer_template: str
    out_of_domain: bool = False


_EVAL_CASES: list[EvalCase] = [
    EvalCase(
        category="pto_sick_leave",
        question="PTO days?",
        expected_keys=frozenset({"pto_balance"}),
        answer_template="Full-time employees accrue 18 PTO days per calendar year and may carry over up to 5 days.",
    ),
    EvalCase(
        category="pto_sick_leave",
        question="How many PTO days do employees accrue and how many unused days carry over?",
        expected_keys=frozenset({"pto_balance"}),
        answer_template="Full-time employees accrue 18 PTO days per calendar year and up to 5 unused PTO days carry over.",
    ),
    EvalCase(
        category="leave_notice",
        question="What advance notice is needed for planned leave?",
        expected_keys=frozenset({"leave_notice"}),
        answer_template="Employees must notify teammates and the client at least four times the number of leave days in advance.",
    ),
    EvalCase(
        category="leave_apply",
        question="How do I apply for leave in Scotty?",
        expected_keys=frozenset({"leave_apply"}),
        answer_template="Submit planned leave requests in the Scotty app under Leave Portal using Apply Leave.",
    ),
    EvalCase(
        category="leave_notice_apply",
        question="Can I take leave on Monday 28 December 2026 and what is the procedure?",
        expected_keys=frozenset({"leave_notice", "leave_apply"}),
        answer_template="Notify teammates and client four times the number of leave days in advance and submit via Scotty app Apply Leave.",
    ),
    EvalCase(
        category="sick_attendance",
        question="I have a bad headache today, can I take sick leave and who do I notify?",
        expected_keys=frozenset({"sick_leave", "attendance"}),
        answer_template="Employees receive 10 paid sick days annually; notify your direct manager in the HR Portal and log sick leave before 10:00 AM.",
    ),
    EvalCase(
        category="attendance",
        question="What are standard office hours and weekly holidays?",
        expected_keys=frozenset({"attendance"}),
        answer_template="Standard office hours are 9:00 AM to 6:30 PM IST Monday through Friday, with Saturday and Sunday as weekly holidays.",
    ),
    EvalCase(
        category="wfh",
        question="What is the work-from-home hybrid schedule?",
        expected_keys=frozenset({"wfh"}),
        answer_template="Employees work on-site Tuesday, Wednesday, and Thursday, and work remotely Monday and Friday.",
    ),
    EvalCase(
        category="expense",
        question="What is the travel meal reimbursement limit and Expensify receipt deadline?",
        expected_keys=frozenset({"expense"}),
        answer_template="Approved travel meals are reimbursed up to $75 per day with receipts in Expensify within 14 calendar days.",
    ),
    EvalCase(
        category="onboarding",
        question="How soon must new hires finish onboarding security training?",
        expected_keys=frozenset({"onboarding"}),
        answer_template="New hires must finish security training and laptop enrollment within 7 calendar days of start date.",
    ),
    EvalCase(
        category="it_security",
        question="What are the password length and VPN rules for IT security?",
        expected_keys=frozenset({"it_security"}),
        answer_template="Passwords require at least 12 characters with MFA enabled, and corporate VPN is mandatory on public Wi-Fi.",
    ),
    EvalCase(
        category="unsupported",
        question="What is the company bicycle leasing stipend?",
        expected_keys=frozenset(),
        answer_template="[NO_EVIDENCE] Uploaded policies do not specify any bicycle leasing stipend.",
        out_of_domain=False,
    ),
    EvalCase(
        category="unsupported",
        question="What is the quantum submarine warp coolant schedule?",
        expected_keys=frozenset(),
        answer_template="[NO_EVIDENCE] Not covered in uploaded policies.",
        out_of_domain=True,
    ),
]


_CONCEPT_GROUPS: list[tuple[str, ...]] = [
    ("pto", "paid time off", "18 pto", "carry over", "carryover", "accrue"),
    ("planned leave", "advance notice", "four times", "notify teammates", "planned absence"),
    ("apply leave", "apply for leave", "scotty", "leave portal", "submit planned leave"),
    ("sick", "paid sick days", "medical certificate", "physician", "headache", "illness"),
    ("unplanned", "hr portal", "10:00 am", "office hours", "9:00 am", "weekly holidays", "saturday", "sunday"),
    ("work-from-home", "wfh", "hybrid", "remote", "on-site", "tuesday", "wednesday", "thursday"),
    ("expense", "reimbursement", "reimbursed", "travel meals", "$75", "expensify", "receipts", "internet stipend"),
    ("onboarding", "new hires", "probation", "start date", "security training", "laptop enrollment"),
    ("it security", "passwords", "12 characters", "mfa", "vpn", "public wi-fi", "lost laptops"),
]


class _ControlledMockSemanticEmbedder:
    """Controlled non-Gemini semantic test double mapping domain synonyms without external API calls."""

    provider_name = "controlled_mock_semantic"
    model_name = "mock-semantic-concept-768"
    dimensions = EMBEDDING_DIM
    is_semantic = True

    def __init__(self) -> None:
        self._base = DeterministicHashEmbeddingProvider(EMBEDDING_DIM)

    def _embed(self, text: str) -> list[float]:
        low = text.lower()
        base = self._base._embed_one(text)
        sem = [0.0] * EMBEDDING_DIM
        for idx, terms in enumerate(_CONCEPT_GROUPS):
            hits = sum(1 for term in terms if term in low)
            if hits:
                for offset in range(16):
                    sem[idx * 18 + offset] += float(min(hits, 4))
        sem_norm = l2_normalize(sem)
        if any(sem_norm):
            return l2_normalize([0.85 * s + 0.15 * b for s, b in zip(sem_norm, base)])
        return base

    def embed_texts(self, texts: list[str], task_type: str = "document") -> EmbeddingResult:
        del task_type
        return EmbeddingResult(
            vectors=[self._embed(t) for t in texts],
            provider_name=self.provider_name,
            model_name=self.model_name,
            dimensions=self.dimensions,
            is_semantic=True,
        )

    def embed_query(self, query: str) -> list[float]:
        return self._embed(query)


class _CountingEmbedder(DeterministicHashEmbeddingProvider):
    def __init__(self) -> None:
        super().__init__()
        self.query_calls: list[str] = []

    def embed_query(self, query: str) -> list[float]:
        self.query_calls.append(query)
        return super().embed_query(query)


class _ScriptedLLM:
    provider_name = "gemini"
    model_name = "gemini-3.5-flash-lite"
    is_external = True
    max_context_tokens = 1_000_000

    def __init__(self, handler=None) -> None:
        self.calls: list[LLMGenerationRequest] = []
        self.handler = handler

    def is_ready(self) -> bool:
        return True

    def generate_answer(self, request: LLMGenerationRequest) -> LLMGenerationResult:
        self.calls.append(request)
        text = self.handler(request) if self.handler else "Grounded policy answer."
        return LLMGenerationResult(
            answer_text=text,
            provider_name=self.provider_name,
            model_name=self.model_name,
            input_tokens=160,
            output_tokens=28,
            latency_ms=15,
            finish_reason="stop",
            is_external=True,
            context_truncated=False,
        )


class TestPhase51RAGQualityAndEvaluation(unittest.TestCase):
    def _build_corpus_db(self, tmpdir: Path, embedder) -> tuple[object, object, dict[str, str]]:
        db_url = f"sqlite:///{(tmpdir / f'p51_{embedder.provider_name}.sqlite').as_posix()}"
        cfg = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        alembic_command.upgrade(cfg, "head")

        engine = create_db_engine(db_url)
        factory = create_session_factory(engine)
        doc_id_to_key: dict[str, str] = {}

        with factory() as s:
            admin = User(
                email="admin.p51@warpdrive.test",
                password_hash=hash_password("AdminStrong123"),
                full_name="Admin P51",
                role="admin",
                is_active=True,
            )
            emp = User(
                email="emp.p51@warpdrive.test",
                password_hash=hash_password("EmpStrong123"),
                full_name="Employee P51",
                role="employee",
                is_active=True,
            )
            s.add_all([admin, emp])
            s.flush()

            vecs = embedder.embed_texts([item[3] for item in _EVAL_CORPUS], task_type="document").vectors
            for idx, ((key, title, heading, content), vec) in enumerate(zip(_EVAL_CORPUS, vecs)):
                checksum = f"{idx:064x}"
                doc = Document(
                    title=title,
                    original_filename=f"{key}.txt",
                    storage_key=build_safe_storage_key(uuid.uuid4(), checksum, "txt"),
                    file_type="txt",
                    file_size=len(content),
                    checksum=checksum,
                    status="indexed",
                    uploaded_by=admin.id,
                )
                s.add(doc)
                s.flush()
                s.add(
                    DocumentChunk(
                        document_id=doc.id,
                        chunk_index=0,
                        content=content,
                        embedding=vec,
                        token_count=len(content.split()),
                        metadata_json={"page_number": 1, "section_heading": heading, "eval_key": key},
                    )
                )
                doc_id_to_key[str(doc.id)] = key
            s.commit()

        seed_test_tenant_databases(factory, tmpdir)
        return engine, factory, doc_id_to_key

    def test_01_intent_aware_query_enrichment_preserves_concise_and_followup_queries(self) -> None:
        # 1. Leave balance/entitlement questions must remain untouched (no Scotty/notice dilution)
        for q in (
            "PTO days?",
            "How many PTO days?",
            "What is the annual PTO balance?",
            "Does unused PTO carry over?",
            "How many paid sick days do full-time employees receive?",
            "What parental and bereavement leave benefits exist?",
        ):
            enriched, expand_k = _enrich_leave_policy_query_with_meta(q)
            self.assertEqual(enriched, q, f"Balance query unexpectedly expanded: {q!r}")
            self.assertFalse(expand_k, f"Balance query should not force top_k=8: {q!r}")
            self.assertIn("leave_balance", _classify_leave_query_intents(q))

        # 2. Leave application & submission questions receive portal/Scotty terms cleanly
        app_q, app_k = _enrich_leave_policy_query_with_meta("How do I apply for leave?")
        self.assertTrue(app_k)
        self.assertIn("Scotty app", app_q)
        self.assertIn("Apply Leave", app_q)
        self.assertNotIn("four times", app_q)

        # 3. Advance notice & approval questions receive notice/workflow terms cleanly
        notice_q, notice_k = _enrich_leave_policy_query_with_meta(
            "What advance notice is needed for planned leave?"
        )
        self.assertTrue(notice_k)
        self.assertIn("four times", notice_q)
        self.assertIn("approval workflow", notice_q)
        self.assertNotIn("Scotty app", notice_q)

        # 4. Combined planned-date readiness + procedure gets both notice and application terms
        combo_q, combo_k = _enrich_leave_policy_query_with_meta(
            "Can I take leave on Monday 28 December 2026 and what is the procedure considering my pending work?"
        )
        self.assertTrue(combo_k)
        self.assertIn("four times", combo_q)
        self.assertIn("Scotty app", combo_q)

        # 5. Sick leave & unplanned attendance reporting receives sick/HR Portal/10:00 AM terms
        sick_q, sick_k = _enrich_leave_policy_query_with_meta(
            "I am facing stomach ache. Can I take leave?"
        )
        self.assertTrue(sick_k)
        self.assertIn("unplanned absence", sick_q)
        self.assertIn("HR Portal", sick_q)
        self.assertIn("medical certificate", sick_q)
        self.assertNotIn("Scotty app", sick_q)

        # 6. General non-leave policy questions remain untouched
        for gen_q in (
            "What is the work-from-home schedule?",
            "What is the business travel meal limit in Expensify?",
            "How soon must new hires complete security training?",
            "Is corporate VPN required on public Wi-Fi?",
        ):
            self.assertEqual(_enrich_leave_policy_query(gen_q), gen_q)

        # 7. Follow-up contextualization preserved without cross-turn topic leakage
        apply_history = [
            ConversationTurn(role="user", content="How do I apply for leave?"),
            ConversationTurn(role="assistant", content="Use the Scotty app Leave Portal."),
        ]
        shift_q = _build_retrieval_query("What about annual PTO balance?", apply_history)
        enriched_shift, shift_expand = _enrich_leave_policy_query_with_meta(
            shift_q,
            intent_text="What about annual PTO balance?",
        )
        self.assertEqual(enriched_shift, shift_q)
        self.assertFalse(shift_expand)

        elliptical_q = _build_retrieval_query("What notice does it require?", apply_history)
        enriched_elliptical, ellip_expand = _enrich_leave_policy_query_with_meta(
            elliptical_q,
            intent_text="What notice does it require?",
        )
        self.assertTrue(ellip_expand)
        self.assertIn("four times", enriched_elliptical)

    def test_02_short_pto_queries_rank_pto_first_and_embed_once_per_question(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            embedder = _CountingEmbedder()
            engine, factory, doc_id_to_key = self._build_corpus_db(Path(td), embedder)
            llm = _ScriptedLLM(
                handler=lambda _req: "Full-time employees accrue 18 PTO days per calendar year. [SOURCES: 1]"
            )
            try:
                retriever = VectorRetriever(embedder)
                with factory() as s:
                    for short_q in (
                        "PTO days?",
                        "How many PTO days?",
                        "Annual PTO days?",
                        "Does unused PTO carry over?",
                    ):
                        calls_before = len(embedder.query_calls)
                        res = run_rag_answer_pipeline(
                            session=s,
                            question=short_q,
                            embedding_provider=embedder,
                            llm_provider=llm,
                            history=[],
                            min_similarity=0.15,
                        )
                        self.assertEqual(
                            len(embedder.query_calls) - calls_before,
                            1,
                            f"Expected exactly 1 embedding query call for {short_q!r}",
                        )
                        self.assertTrue(res.has_evidence, f"Short PTO query missed evidence: {short_q!r}")
                        self.assertGreaterEqual(len(res.citations), 1)
                        self.assertEqual(doc_id_to_key[res.citations[0].document_id], "pto_balance")

                    # Direct retriever rank-1 check on the shortest 2-word query
                    top_hits = retriever.retrieve(
                        s,
                        _enrich_leave_policy_query("PTO days?"),
                        top_k=5,
                        min_similarity=0.15,
                    )
                    self.assertGreaterEqual(len(top_hits), 1)
                    self.assertEqual(doc_id_to_key[top_hits[0].document_id], "pto_balance")
                    self.assertGreater(top_hits[0].similarity_score, 0.30)

                    # Confirm single embedding call for all non-balance intents as well
                    for q in (
                        "How do I apply for leave?",
                        "What advance notice is needed for planned leave?",
                        "I have a headache, can I take sick leave?",
                        "What is the WFH hybrid schedule?",
                    ):
                        before = len(embedder.query_calls)
                        run_rag_answer_pipeline(
                            session=s,
                            question=q,
                            embedding_provider=embedder,
                            llm_provider=llm,
                            history=[],
                            min_similarity=0.15,
                        )
                        self.assertEqual(len(embedder.query_calls) - before, 1, q)
            finally:
                engine.dispose()

        # Synonym-heavy PTO query ("Annual PTO balance?") requires semantic concept mapping
        with tempfile.TemporaryDirectory() as td2:
            sem_emb = _ControlledMockSemanticEmbedder()
            sem_engine, sem_factory, sem_map = self._build_corpus_db(Path(td2), sem_emb)
            try:
                with sem_factory() as s:
                    res_bal = run_rag_answer_pipeline(
                        session=s,
                        question="Annual PTO balance?",
                        embedding_provider=sem_emb,
                        llm_provider=llm,
                        history=[],
                        min_similarity=0.15,
                        semantic_min_similarity=0.58,
                    )
                    self.assertTrue(res_bal.has_evidence)
                    self.assertEqual(sem_map[res_bal.citations[0].document_id], "pto_balance")
            finally:
                sem_engine.dispose()

    def test_03_duplicate_chunk_dedup_and_currency_grounding(self) -> None:
        base_chunk = RetrievedChunk(
            chunk_id="c1",
            document_id="d1",
            title="Expense Policy",
            original_filename="expense.txt",
            chunk_index=0,
            page_number=1,
            section_heading="Meals",
            content="Approved business travel meals are reimbursed up to $75 per day with itemized receipts.",
            similarity_score=0.91,
        )
        punct_dup = RetrievedChunk(
            chunk_id="c2",
            document_id="d2",
            title="Expense Copy",
            original_filename="expense_copy.txt",
            chunk_index=0,
            page_number=1,
            section_heading="Meals",
            content="  Approved business travel meals are reimbursed up to $75 per day with itemized receipts ",
            similarity_score=0.88,
        )
        distinct_overlap = RetrievedChunk(
            chunk_id="c3",
            document_id="d1",
            title="Expense Policy",
            original_filename="expense.txt",
            chunk_index=1,
            page_number=2,
            section_heading="Internet",
            content="with itemized receipts within 14 calendar days. Home internet stipend is $50 per month.",
            similarity_score=0.79,
        )
        built = build_rag_context([base_chunk, punct_dup, distinct_overlap], max_context_chars=2500, max_chunks=5)
        self.assertEqual([c.chunk_id for c in built.included_chunks], ["c1", "c3"])

        with tempfile.TemporaryDirectory() as td:
            embedder = DeterministicHashEmbeddingProvider()
            engine, factory, _ = self._build_corpus_db(Path(td), embedder)
            llm = _ScriptedLLM()
            try:
                with factory() as s:
                    # Verified suffix USD expression matches prefix $75 from Expense Reimbursement Policy
                    llm.handler = lambda _req: "Travel meals are capped at 75 USD per day with itemized receipts. [SOURCES: 1]"
                    res_ok = run_rag_answer_pipeline(
                        session=s,
                        question="What is the travel meal reimbursement limit and Expensify receipt deadline?",
                        embedding_provider=embedder,
                        llm_provider=llm,
                        history=[],
                        min_similarity=0.15,
                    )
                    self.assertTrue(res_ok.has_evidence)
                    self.assertIn("75 USD", res_ok.answer_text)
                    self.assertEqual(len(res_ok.citations), 1)

                    # Unverified currency hallucination is stripped/refused cleanly
                    llm.handler = lambda _req: "Travel meals are reimbursed up to $250 per day."
                    res_bad = run_rag_answer_pipeline(
                        session=s,
                        question="What is the travel meal reimbursement limit and Expensify receipt deadline?",
                        embedding_provider=embedder,
                        llm_provider=llm,
                        history=[],
                        min_similarity=0.15,
                    )
                    self.assertFalse(res_bad.has_evidence)
                    self.assertEqual(res_bad.citations, [])
            finally:
                engine.dispose()

    def test_04_offline_evaluation_corpus_metrics_deterministic_and_controlled_semantic_mock(self) -> None:
        configs = [
            ("deterministic_hash", DeterministicHashEmbeddingProvider(), 0.15, 0.90, 0.90, 0.90, 1.0),
            ("controlled_mock_semantic", _ControlledMockSemanticEmbedder(), 0.58, 1.00, 1.00, 1.00, 1.0),
        ]
        for label, embedder, min_sim, min_recall, min_mrr, min_cit_acc, min_refusal_acc in configs:
            with tempfile.TemporaryDirectory() as td:
                engine, factory, doc_id_to_key = self._build_corpus_db(Path(td), embedder)
                llm = _ScriptedLLM()
                try:
                    retriever = VectorRetriever(embedder)
                    recall_scores: list[float] = []
                    rr_scores: list[float] = []
                    cit_correct = 0
                    unsupp_correct = 0
                    unsupp_total = 0
                    retrieval_failures: list[str] = []

                    with factory() as s:
                        for case in _EVAL_CASES:
                            enriched_q, expand_k = _enrich_leave_policy_query_with_meta(case.question)
                            top_k = 8 if expand_k else 5
                            hits = retriever.retrieve(s, enriched_q, top_k=top_k, min_similarity=min_sim)
                            ranked_keys = [doc_id_to_key[h.document_id] for h in hits[:top_k]]

                            if case.expected_keys:
                                recall = len(case.expected_keys & set(ranked_keys)) / len(case.expected_keys)
                                rr = next(
                                    (1.0 / (i + 1) for i, k in enumerate(ranked_keys) if k in case.expected_keys),
                                    0.0,
                                )
                                recall_scores.append(recall)
                                rr_scores.append(rr)
                                if recall < 1.0:
                                    retrieval_failures.append(f"{label}:{case.question}")

                                llm.handler = lambda _req, text=case.answer_template: text
                                ans = run_rag_answer_pipeline(
                                    session=s,
                                    question=case.question,
                                    embedding_provider=embedder,
                                    llm_provider=llm,
                                    history=[],
                                    min_similarity=min_sim,
                                    semantic_min_similarity=0.58 if embedder.is_semantic else None,
                                )
                                cited_keys = {doc_id_to_key[c.document_id] for c in ans.citations}
                                if cited_keys == set(case.expected_keys) and ans.has_evidence:
                                    cit_correct += 1
                            else:
                                unsupp_total += 1
                                llm.handler = lambda _req, text=case.answer_template: text
                                ans = run_rag_answer_pipeline(
                                    session=s,
                                    question=case.question,
                                    embedding_provider=embedder,
                                    llm_provider=llm,
                                    history=[],
                                    min_similarity=min_sim,
                                    semantic_min_similarity=0.58 if embedder.is_semantic else None,
                                )
                                if case.out_of_domain and embedder.provider_name == "deterministic_hash":
                                    self.assertEqual(ans.provider_name, "rag_guard")
                                if not ans.has_evidence and ans.citations == []:
                                    unsupp_correct += 1

                    avg_recall = sum(recall_scores) / len(recall_scores)
                    mrr = sum(rr_scores) / len(rr_scores)
                    cit_acc = cit_correct / len(recall_scores)
                    refusal_acc = unsupp_correct / unsupp_total

                    self.assertGreaterEqual(avg_recall, min_recall, f"{label} recall={avg_recall}, failures={retrieval_failures}")
                    self.assertGreaterEqual(mrr, min_mrr, f"{label} mrr={mrr}")
                    self.assertGreaterEqual(cit_acc, min_cit_acc, f"{label} cit_acc={cit_acc}")
                    self.assertGreaterEqual(refusal_acc, min_refusal_acc, f"{label} refusal_acc={refusal_acc}")
                finally:
                    engine.dispose()


if __name__ == "__main__":
    unittest.main()
