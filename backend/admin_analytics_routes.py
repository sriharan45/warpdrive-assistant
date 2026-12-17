"""Protected Admin Overview, Real-Data Analytics & Safe Settings APIs (Phase 24)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any
import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.auth_dependencies import require_admin
from backend.config import BackendSettings
from backend.database import get_db_session
from backend.models import AuditLog, Document, Invitation, UsageEvent, User, utcnow
from backend.security import ensure_utc


admin_analytics_router = APIRouter(prefix="/api/admin", tags=["admin-analytics"])


class RecentActivityOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    action: str
    target_type: str | None = None
    target_id: str | None = None
    actor_email: str | None = None
    created_at: datetime
    metadata: dict[str, Any]


class AdminOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_employees: int
    active_employees: int
    suspended_employees: int
    pending_activation_employees: int
    total_documents: int
    indexed_documents: int
    failed_documents: int
    total_questions: int
    helpful_feedback_count: int
    unhelpful_feedback_count: int
    recent_activity: list[RecentActivityOut]


class QuestionsPerDayPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: str
    questions: int
    avg_latency_ms: float | None = None


class ProviderUsagePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    model_name: str
    requests: int
    success_count: int
    no_evidence_count: int
    error_count: int
    avg_latency_ms: float | None = None
    total_input_tokens: int
    total_output_tokens: int


class DocumentStatusCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indexed: int
    failed: int
    processing: int
    uploaded: int
    deleted: int
    by_file_type: dict[str, int]


class AdminAnalyticsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions_per_day: list[QuestionsPerDayPoint]
    feedback_summary: dict[str, int]
    employee_summary: dict[str, int]
    document_summary: DocumentStatusCounts
    provider_usage: list[ProviderUsagePoint]


class AdminSafeSettingsResponse(BaseModel):
    """Strictly non-secret runtime operational settings for Admin inspection."""

    model_config = ConfigDict(extra="forbid")

    llm_provider: str
    gemini_model: str
    gemini_configured: bool
    llm_ready: bool
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int
    document_storage_provider: str
    r2_configured: bool
    max_upload_file_bytes: int
    chunk_size: int
    chunk_overlap: int
    rag_top_k: int
    rag_min_similarity: float
    rag_max_context_chars: int
    max_output_tokens: int
    gemini_timeout_seconds: float
    chat_max_question_chars: int
    chat_rate_limit_max_requests: int
    chat_rate_limit_window_seconds: int
    tinylm_loaded: bool


def _count_employee_states(session: Session) -> tuple[int, int, int, int]:
    now = utcnow()
    active_emp = int(
        session.scalar(
            select(func.count()).select_from(User).where(User.role == "employee", User.is_active.is_(True))
        )
        or 0
    )
    suspended_emp = int(
        session.scalar(
            select(func.count()).select_from(User).where(User.role == "employee", User.is_active.is_(False))
        )
        or 0
    )
    registered_emails = {
        e.lower()
        for e in session.scalars(select(User.email).where(User.role == "employee")).all()
    }
    pending_invs = session.scalars(
        select(Invitation).where(
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.locked_at.is_(None),
            Invitation.failed_attempts < 5,
        )
    ).all()
    pending_emails = {
        inv.email.lower()
        for inv in pending_invs
        if inv.email.lower() not in registered_emails and ensure_utc(inv.expires_at) > now
    }
    pending_count = len(pending_emails)
    total_emp = active_emp + suspended_emp + pending_count
    return total_emp, active_emp, suspended_emp, pending_count


@admin_analytics_router.get("/overview", response_model=AdminOverviewResponse)
def get_admin_overview(
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminOverviewResponse:
    """Return factual backend counts for Admin Dashboard Overview."""
    total_emp, active_emp, suspended_emp, pending_emp = _count_employee_states(session)

    total_docs = int(
        session.scalar(select(func.count()).select_from(Document).where(Document.status != "deleted")) or 0
    )
    indexed_docs = int(
        session.scalar(select(func.count()).select_from(Document).where(Document.status == "indexed")) or 0
    )
    failed_docs = int(
        session.scalar(select(func.count()).select_from(Document).where(Document.status == "failed")) or 0
    )
    total_questions = int(
        session.scalar(select(func.count()).select_from(UsageEvent)) or 0
    )
    helpful_fb = int(
        session.scalar(
            select(func.count()).select_from(UsageEvent).where(UsageEvent.feedback_rating == "helpful")
        )
        or 0
    )
    unhelpful_fb = int(
        session.scalar(
            select(func.count()).select_from(UsageEvent).where(UsageEvent.feedback_rating == "unhelpful")
        )
        or 0
    )

    recent_rows = session.execute(
        select(AuditLog, User.email)
        .outerjoin(User, AuditLog.actor_user_id == User.id)
        .order_by(AuditLog.created_at.desc())
        .limit(12)
    ).all()
    recent_activity = [
        RecentActivityOut(
            id=ev.id,
            action=ev.action,
            target_type=ev.target_type,
            target_id=ev.target_id,
            actor_email=actor_email,
            created_at=ev.created_at,
            metadata=ev.metadata_json or {},
        )
        for ev, actor_email in recent_rows
    ]

    return AdminOverviewResponse(
        total_employees=total_emp,
        active_employees=active_emp,
        suspended_employees=suspended_emp,
        pending_activation_employees=pending_emp,
        total_documents=total_docs,
        indexed_documents=indexed_docs,
        failed_documents=failed_docs,
        total_questions=total_questions,
        helpful_feedback_count=helpful_fb,
        unhelpful_feedback_count=unhelpful_fb,
        recent_activity=recent_activity,
    )


@admin_analytics_router.get("/analytics", response_model=AdminAnalyticsResponse)
def get_admin_analytics(
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminAnalyticsResponse:
    """Compute Recharts-ready time series and breakdowns strictly from recorded DB rows."""
    _total_emp, active_emp, suspended_emp, pending_emp = _count_employee_states(session)

    usage_rows = session.scalars(
        select(UsageEvent).order_by(UsageEvent.created_at.asc())
    ).all()

    daily_counts: dict[str, int] = defaultdict(int)
    daily_latencies: dict[str, list[int]] = defaultdict(list)
    provider_buckets: dict[tuple[str, str], list[UsageEvent]] = defaultdict(list)

    for ev in usage_rows:
        day_str = ensure_utc(ev.created_at).strftime("%Y-%m-%d")
        daily_counts[day_str] += 1
        daily_latencies[day_str].append(int(ev.latency_ms))
        provider_buckets[(ev.provider, ev.model_name)].append(ev)

    questions_per_day = [
        QuestionsPerDayPoint(
            date=day,
            questions=daily_counts[day],
            avg_latency_ms=round(sum(daily_latencies[day]) / len(daily_latencies[day]), 1)
            if daily_latencies[day]
            else None,
        )
        for day in sorted(daily_counts.keys())[-30:]
    ]

    provider_usage: list[ProviderUsagePoint] = []
    for (prov_name, mod_name), ev_list in sorted(provider_buckets.items()):
        lats = [e.latency_ms for e in ev_list]
        provider_usage.append(
            ProviderUsagePoint(
                provider=prov_name,
                model_name=mod_name,
                requests=len(ev_list),
                success_count=sum(1 for e in ev_list if e.status == "success"),
                no_evidence_count=sum(1 for e in ev_list if e.status == "no_evidence"),
                error_count=sum(1 for e in ev_list if e.status in {"error", "rate_limited", "timeout"}),
                avg_latency_ms=round(sum(lats) / len(lats), 1) if lats else None,
                total_input_tokens=sum(int(e.input_tokens or 0) for e in ev_list),
                total_output_tokens=sum(int(e.output_tokens or 0) for e in ev_list),
            )
        )

    helpful_fb = int(
        session.scalar(
            select(func.count()).select_from(UsageEvent).where(UsageEvent.feedback_rating == "helpful")
        )
        or 0
    )
    unhelpful_fb = int(
        session.scalar(
            select(func.count()).select_from(UsageEvent).where(UsageEvent.feedback_rating == "unhelpful")
        )
        or 0
    )

    docs = session.scalars(select(Document)).all()
    status_counts = {"indexed": 0, "failed": 0, "processing": 0, "uploaded": 0, "deleted": 0}
    type_counts = {"pdf": 0, "docx": 0, "txt": 0}
    for d in docs:
        if d.status in status_counts:
            status_counts[d.status] += 1
        if d.status != "deleted" and d.file_type in type_counts:
            type_counts[d.file_type] += 1

    return AdminAnalyticsResponse(
        questions_per_day=questions_per_day,
        feedback_summary={
            "helpful": helpful_fb,
            "unhelpful": unhelpful_fb,
            "total": helpful_fb + unhelpful_fb,
        },
        employee_summary={
            "active": active_emp,
            "suspended": suspended_emp,
            "pending_activation": pending_emp,
        },
        document_summary=DocumentStatusCounts(
            indexed=status_counts["indexed"],
            failed=status_counts["failed"],
            processing=status_counts["processing"],
            uploaded=status_counts["uploaded"],
            deleted=status_counts["deleted"],
            by_file_type=type_counts,
        ),
        provider_usage=provider_usage,
    )


@admin_analytics_router.get("/settings", response_model=AdminSafeSettingsResponse)
def get_admin_settings(
    request: Request,
    _admin_user: User = Depends(require_admin),
) -> AdminSafeSettingsResponse:
    """Expose strictly non-secret configuration metadata for Admin Portal Settings."""
    settings: BackendSettings = request.app.state.settings
    engine = getattr(request.app.state, "engine", None)
    llm_provider = getattr(request.app.state, "llm_provider", None)

    return AdminSafeSettingsResponse(
        llm_provider=settings.llm_provider,
        gemini_model=settings.gemini_model,
        gemini_configured=bool(settings.gemini_api_key),
        llm_ready=bool(llm_provider is not None and llm_provider.is_ready()),
        embedding_provider=settings.embedding_provider,
        embedding_model=(
            settings.gemini_embedding_model
            if settings.embedding_provider == "gemini"
            else "blake2b-ngram-hash-768"
        ),
        embedding_dimension=settings.embedding_dimension,
        document_storage_provider=settings.document_storage_provider,
        r2_configured=all(
            [
                settings.r2_endpoint_url,
                settings.r2_bucket_name,
                settings.r2_access_key_id,
                settings.r2_secret_access_key,
            ]
        ),
        max_upload_file_bytes=settings.max_upload_file_bytes,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        rag_top_k=settings.rag_top_k,
        rag_min_similarity=settings.rag_min_similarity,
        rag_max_context_chars=settings.rag_max_context_chars,
        max_output_tokens=settings.max_output_tokens,
        gemini_timeout_seconds=settings.gemini_timeout_seconds,
        chat_max_question_chars=settings.chat_max_question_chars,
        chat_rate_limit_max_requests=settings.chat_rate_limit_max_requests,
        chat_rate_limit_window_seconds=settings.chat_rate_limit_window_seconds,
        tinylm_loaded=bool(engine is not None and getattr(engine, "is_loaded", False)),
    )
