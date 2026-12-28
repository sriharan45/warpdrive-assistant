"""Protected Admin Overview, Real-Data Analytics & Safe Settings APIs (Phase 24)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from backend.auth_dependencies import require_admin
from backend.config import BackendSettings
from backend.database import get_db_session
from backend.models import AuditLog, Document, Invitation, UsageEvent, User, utcnow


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
    """Count employee states and distinct eligible invitations without loading PII rows."""
    now = utcnow()
    employee_state_rows = session.execute(
        select(User.is_active, func.count(User.id))
        .where(User.role == "employee")
        .group_by(User.is_active)
    ).all()
    employee_counts = {bool(is_active): int(count) for is_active, count in employee_state_rows}
    active_emp = employee_counts.get(True, 0)
    suspended_emp = employee_counts.get(False, 0)

    registered_employee_exists = (
        select(User.id)
        .where(
            User.role == "employee",
            func.lower(User.email) == func.lower(Invitation.email),
        )
        .exists()
    )
    pending_count = int(
        session.scalar(
            select(func.count(func.distinct(func.lower(Invitation.email)))).where(
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.locked_at.is_(None),
                Invitation.failed_attempts < 5,
                Invitation.expires_at > now,
                ~registered_employee_exists,
            )
        )
        or 0
    )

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
    """Compute analytics in SQL so response size does not dictate ORM row materialization."""
    _total_emp, active_emp, suspended_emp, pending_emp = _count_employee_states(session)

    # Keep day boundaries in UTC on PostgreSQL. SQLite stores the test timestamps as
    # naive UTC values, so DATE(created_at) is equivalent for the local test database.
    dialect_name = session.get_bind().dialect.name
    day_bucket = (
        func.date(func.timezone("UTC", UsageEvent.created_at))
        if dialect_name == "postgresql"
        else func.date(UsageEvent.created_at)
    )
    daily_rows = session.execute(
        select(
            day_bucket.label("day"),
            func.count(UsageEvent.id).label("questions"),
            func.avg(UsageEvent.latency_ms).label("avg_latency_ms"),
        )
        .group_by(day_bucket)
        .order_by(day_bucket.desc())
        .limit(30)
    ).all()
    questions_per_day = [
        QuestionsPerDayPoint(
            date=str(row.day),
            questions=int(row.questions),
            avg_latency_ms=round(float(row.avg_latency_ms), 1)
            if row.avg_latency_ms is not None
            else None,
        )
        for row in reversed(daily_rows)
    ]

    success_count = func.coalesce(
        func.sum(case((UsageEvent.status == "success", 1), else_=0)), 0
    )
    no_evidence_count = func.coalesce(
        func.sum(case((UsageEvent.status == "no_evidence", 1), else_=0)), 0
    )
    error_count = func.coalesce(
        func.sum(
            case(
                (UsageEvent.status.in_(("error", "rate_limited", "timeout")), 1),
                else_=0,
            )
        ),
        0,
    )
    provider_rows = session.execute(
        select(
            UsageEvent.provider.label("provider"),
            UsageEvent.model_name.label("model_name"),
            func.count(UsageEvent.id).label("requests"),
            success_count.label("success_count"),
            no_evidence_count.label("no_evidence_count"),
            error_count.label("error_count"),
            func.avg(UsageEvent.latency_ms).label("avg_latency_ms"),
            func.coalesce(func.sum(UsageEvent.input_tokens), 0).label("total_input_tokens"),
            func.coalesce(func.sum(UsageEvent.output_tokens), 0).label("total_output_tokens"),
        )
        .group_by(UsageEvent.provider, UsageEvent.model_name)
        .order_by(UsageEvent.provider.asc(), UsageEvent.model_name.asc())
    ).all()
    provider_usage = [
        ProviderUsagePoint(
            provider=row.provider,
            model_name=row.model_name,
            requests=int(row.requests),
            success_count=int(row.success_count or 0),
            no_evidence_count=int(row.no_evidence_count or 0),
            error_count=int(row.error_count or 0),
            avg_latency_ms=round(float(row.avg_latency_ms), 1)
            if row.avg_latency_ms is not None
            else None,
            total_input_tokens=int(row.total_input_tokens or 0),
            total_output_tokens=int(row.total_output_tokens or 0),
        )
        for row in provider_rows
    ]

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

    status_counts = {"indexed": 0, "failed": 0, "processing": 0, "uploaded": 0, "deleted": 0}
    for row in session.execute(
        select(Document.status, func.count(Document.id)).group_by(Document.status)
    ).all():
        if row[0] in status_counts:
            status_counts[row[0]] = int(row[1])

    type_counts = {"pdf": 0, "docx": 0, "txt": 0}
    for row in session.execute(
        select(Document.file_type, func.count(Document.id))
        .where(Document.status != "deleted")
        .group_by(Document.file_type)
    ).all():
        if row[0] in type_counts:
            type_counts[row[0]] = int(row[1])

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
