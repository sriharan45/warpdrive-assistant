"""Protected Admin Review APIs routing explicitly to tenant DBs for transcripts/feedback and control plane for Usage (Phase 23/34)."""

from __future__ import annotations

from datetime import datetime
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, selectinload

from backend.auth_dependencies import require_admin
from backend.chat_routes import build_chat_messages_out
from backend.chat_schemas import (
    AdminConversationDetailResponse,
    AdminConversationListResponse,
    AdminConversationSummary,
    AdminFeedbackItem,
    AdminFeedbackListResponse,
    AdminUsageEventOut,
    AdminUsageResponse,
    AdminUsageSummary,
)
from backend.database import get_db_session
from backend.models import EmployeeTenantDatabase, UsageEvent, User
from backend.security import ensure_utc
from backend.tenant_models import TenantConversation, TenantFeedback, TenantMessage
from backend.tenant_router import TenantClientManager


admin_chat_router = APIRouter(prefix="/api/admin", tags=["admin-chat-review"])


def _iter_ready_tenant_clients(
    request: Request,
    control_session: Session,
    *,
    employee_id: uuid.UUID | None = None,
):
    manager: TenantClientManager | None = getattr(request.app.state, "tenant_client_manager", None)
    if manager is None:
        return []
    stmt = (
        select(EmployeeTenantDatabase, User)
        .join(User, EmployeeTenantDatabase.employee_id == User.id)
        .where(
            EmployeeTenantDatabase.provisioning_status == "ready",
            EmployeeTenantDatabase.encrypted_connection_uri.is_not(None),
        )
        .order_by(User.created_at.asc())
    )
    if employee_id is not None:
        stmt = stmt.where(EmployeeTenantDatabase.employee_id == employee_id)

    rows = control_session.execute(stmt).all()
    resolved = []
    for _reg, user in rows:
        try:
            clients = manager.resolve_for_employee(
                control_session,
                employee_id=user.id,
                allow_suspended=True,
            )
            resolved.append((user, clients))
        except Exception:
            continue
    control_session.commit()
    return resolved


@admin_chat_router.get("/conversations", response_model=AdminConversationListResponse)
def admin_list_conversations(
    request: Request,
    employee_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    include_deleted: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminConversationListResponse:
    """List employee conversations explicitly from isolated tenant DBs for admin audit."""
    tenants = _iter_ready_tenant_clients(request, session, employee_id=employee_id)
    collected: list[AdminConversationSummary] = []

    for emp, clients in tenants:
        with clients.session_factory() as t_sess:
            filters = [TenantConversation.employee_id == emp.id]
            if not include_deleted:
                filters.append(TenantConversation.deleted_at.is_(None))
            if date_from is not None:
                filters.append(TenantConversation.created_at >= ensure_utc(date_from))
            if date_to is not None:
                filters.append(TenantConversation.created_at <= ensure_utc(date_to))
            if search and search.strip():
                pattern = f"%{search.strip()}%"
                msg_match = exists(
                    select(TenantMessage.id).where(
                        TenantMessage.conversation_id == TenantConversation.id,
                        TenantMessage.content.ilike(pattern),
                    )
                )
                filters.append(TenantConversation.title.ilike(pattern) | msg_match)

            rows = t_sess.scalars(
                select(TenantConversation)
                .where(*filters)
                .order_by(TenantConversation.updated_at.desc(), TenantConversation.id.asc())
            ).all()
            for conv in rows:
                msg_count = int(
                    t_sess.scalar(
                        select(func.count())
                        .select_from(TenantMessage)
                        .where(TenantMessage.conversation_id == conv.id)
                    )
                    or 0
                )
                collected.append(
                    AdminConversationSummary(
                        id=conv.id,
                        employee_id=emp.id,
                        employee_email=emp.email,
                        employee_name=emp.full_name,
                        title=conv.title,
                        message_count=msg_count,
                        created_at=conv.created_at,
                        updated_at=conv.updated_at,
                        deleted_at=conv.deleted_at,
                    )
                )

    collected.sort(key=lambda item: (item.updated_at, str(item.id)), reverse=True)
    total = len(collected)
    return AdminConversationListResponse(items=collected[offset : offset + limit], total=total)


@admin_chat_router.get("/conversations/{conversation_id}", response_model=AdminConversationDetailResponse)
def admin_get_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    employee_id: uuid.UUID | None = Query(default=None),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminConversationDetailResponse:
    """Inspect a full conversation via authorized tenant routing (no central transcript copies)."""
    tenants = _iter_ready_tenant_clients(request, session, employee_id=employee_id)
    for emp, clients in tenants:
        with clients.session_factory() as t_sess:
            conv = t_sess.scalar(
                select(TenantConversation)
                .options(
                    selectinload(TenantConversation.messages).selectinload(TenantMessage.citations),
                    selectinload(TenantConversation.messages).selectinload(TenantMessage.feedback_items),
                )
                .where(
                    TenantConversation.id == conversation_id,
                    TenantConversation.employee_id == emp.id,
                )
            )
            if conv is not None:
                return AdminConversationDetailResponse(
                    id=conv.id,
                    employee_id=emp.id,
                    employee_email=emp.email,
                    employee_name=emp.full_name,
                    title=conv.title,
                    created_at=conv.created_at,
                    updated_at=conv.updated_at,
                    deleted_at=conv.deleted_at,
                    messages=build_chat_messages_out(conv.messages),
                )

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Conversation not found.",
    )


@admin_chat_router.get("/feedback", response_model=AdminFeedbackListResponse)
def admin_list_feedback(
    request: Request,
    rating: str | None = Query(default=None),
    employee_id: uuid.UUID | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminFeedbackListResponse:
    """Review employee feedback across tenant DBs via explicit authorized tenant routing."""
    if rating is not None and rating not in {"helpful", "unhelpful"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid rating filter; must be 'helpful' or 'unhelpful'.",
        )

    tenants = _iter_ready_tenant_clients(request, session, employee_id=employee_id)
    collected: list[AdminFeedbackItem] = []

    for emp, clients in tenants:
        with clients.session_factory() as t_sess:
            filters = [TenantFeedback.employee_id == emp.id]
            if rating is not None:
                filters.append(TenantFeedback.rating == rating)
            if date_from is not None:
                filters.append(TenantFeedback.created_at >= ensure_utc(date_from))
            if date_to is not None:
                filters.append(TenantFeedback.created_at <= ensure_utc(date_to))

            rows = t_sess.execute(
                select(TenantFeedback, TenantMessage)
                .join(TenantMessage, TenantFeedback.message_id == TenantMessage.id)
                .where(*filters)
                .order_by(TenantFeedback.created_at.desc(), TenantFeedback.id.asc())
            ).all()
            for fb, msg in rows:
                excerpt = msg.content if len(msg.content) <= 240 else msg.content[:237].rstrip() + "..."
                collected.append(
                    AdminFeedbackItem(
                        id=fb.id,
                        message_id=msg.id,
                        conversation_id=msg.conversation_id,
                        employee_id=emp.id,
                        employee_email=emp.email,
                        rating=fb.rating,  # type: ignore[arg-type]
                        reason=fb.reason,
                        assistant_excerpt=excerpt,
                        provider=msg.provider,
                        model_name=msg.model_name,
                        created_at=fb.created_at,
                    )
                )

    collected.sort(key=lambda item: (item.created_at, str(item.id)), reverse=True)
    total = len(collected)
    return AdminFeedbackListResponse(items=collected[offset : offset + limit], total=total)


@admin_chat_router.get("/usage", response_model=AdminUsageResponse)
def admin_list_usage(
    employee_id: uuid.UUID | None = Query(default=None),
    provider: str | None = Query(default=None, max_length=64),
    status_filter: str | None = Query(default=None, alias="status"),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminUsageResponse:
    """Review aggregate provider token consumption, latencies, and request statuses."""
    filters = []
    if employee_id is not None:
        filters.append(UsageEvent.employee_id == employee_id)
    if provider is not None and provider.strip():
        filters.append(UsageEvent.provider == provider.strip())
    if status_filter is not None:
        if status_filter not in {"success", "no_evidence", "error", "rate_limited", "timeout"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid usage status filter.",
            )
        filters.append(UsageEvent.status == status_filter)
    if date_from is not None:
        filters.append(UsageEvent.created_at >= ensure_utc(date_from))
    if date_to is not None:
        filters.append(UsageEvent.created_at <= ensure_utc(date_to))

    agg_row = session.execute(
        select(
            func.count(UsageEvent.id),
            func.coalesce(func.sum(UsageEvent.input_tokens), 0),
            func.coalesce(func.sum(UsageEvent.output_tokens), 0),
            func.avg(UsageEvent.latency_ms),
        ).where(*filters)
    ).one()
    total = int(agg_row[0] or 0)
    total_in = int(agg_row[1] or 0)
    total_out = int(agg_row[2] or 0)
    avg_lat = round(float(agg_row[3]), 2) if agg_row[3] is not None else None

    status_counts = {
        s: int(
            session.scalar(
                select(func.count()).select_from(UsageEvent).where(*filters, UsageEvent.status == s)
            )
            or 0
        )
        for s in ("success", "no_evidence", "error", "rate_limited", "timeout")
    }

    rows = session.execute(
        select(UsageEvent, User.email)
        .join(User, UsageEvent.employee_id == User.id)
        .where(*filters)
        .order_by(UsageEvent.created_at.desc(), UsageEvent.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    items = [
        AdminUsageEventOut(
            id=ev.id,
            employee_id=ev.employee_id,
            employee_email=emp_email,
            conversation_id=ev.conversation_id,
            message_id=ev.message_id,
            provider=ev.provider,
            model_name=ev.model_name,
            input_tokens=ev.input_tokens,
            output_tokens=ev.output_tokens,
            latency_ms=ev.latency_ms,
            status=ev.status,
            created_at=ev.created_at,
        )
        for ev, emp_email in rows
    ]

    return AdminUsageResponse(
        summary=AdminUsageSummary(
            total_requests=total,
            success_count=status_counts["success"],
            no_evidence_count=status_counts["no_evidence"],
            error_count=status_counts["error"],
            rate_limited_count=status_counts["rate_limited"],
            timeout_count=status_counts["timeout"],
            total_input_tokens=total_in,
            total_output_tokens=total_out,
            avg_latency_ms=avg_lat,
        ),
        items=items,
        total=total,
    )
