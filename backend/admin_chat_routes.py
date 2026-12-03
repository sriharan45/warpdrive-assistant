"""Protected Admin Review APIs for Conversations, Citations, Feedback, and Usage (Phase 23)."""

from __future__ import annotations

from datetime import datetime
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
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
from backend.models import Conversation, Feedback, Message, UsageEvent, User
from backend.security import ensure_utc


admin_chat_router = APIRouter(prefix="/api/admin", tags=["admin-chat-review"])


@admin_chat_router.get("/conversations", response_model=AdminConversationListResponse)
def admin_list_conversations(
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
    """List employee conversations (including soft-deleted ones by default) for admin audit."""
    filters = []
    if employee_id is not None:
        filters.append(Conversation.employee_id == employee_id)
    if not include_deleted:
        filters.append(Conversation.deleted_at.is_(None))
    if date_from is not None:
        filters.append(Conversation.created_at >= ensure_utc(date_from))
    if date_to is not None:
        filters.append(Conversation.created_at <= ensure_utc(date_to))
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        msg_match = exists(
            select(Message.id).where(
                Message.conversation_id == Conversation.id,
                Message.content.ilike(pattern),
            )
        )
        filters.append(Conversation.title.ilike(pattern) | msg_match)

    total = int(
        session.scalar(select(func.count()).select_from(Conversation).where(*filters)) or 0
    )
    rows = session.execute(
        select(Conversation, User)
        .join(User, Conversation.employee_id == User.id)
        .where(*filters)
        .order_by(Conversation.updated_at.desc(), Conversation.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    items: list[AdminConversationSummary] = []
    for conv, emp in rows:
        msg_count = int(
            session.scalar(
                select(func.count()).select_from(Message).where(Message.conversation_id == conv.id)
            )
            or 0
        )
        items.append(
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
    return AdminConversationListResponse(items=items, total=total)


@admin_chat_router.get("/conversations/{conversation_id}", response_model=AdminConversationDetailResponse)
def admin_get_conversation(
    conversation_id: uuid.UUID,
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminConversationDetailResponse:
    """Inspect a full conversation (including retained deleted records, citations, and feedback)."""
    row = session.execute(
        select(Conversation, User)
        .join(User, Conversation.employee_id == User.id)
        .options(
            selectinload(Conversation.messages).selectinload(Message.citations),
            selectinload(Conversation.messages).selectinload(Message.feedback_items),
        )
        .where(Conversation.id == conversation_id)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    conv, emp = row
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


@admin_chat_router.get("/feedback", response_model=AdminFeedbackListResponse)
def admin_list_feedback(
    rating: str | None = Query(default=None),
    employee_id: uuid.UUID | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminFeedbackListResponse:
    """Review employee feedback across assistant responses."""
    filters = []
    if rating is not None:
        if rating not in {"helpful", "unhelpful"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid rating filter; must be 'helpful' or 'unhelpful'.",
            )
        filters.append(Feedback.rating == rating)
    if employee_id is not None:
        filters.append(Feedback.employee_id == employee_id)
    if date_from is not None:
        filters.append(Feedback.created_at >= ensure_utc(date_from))
    if date_to is not None:
        filters.append(Feedback.created_at <= ensure_utc(date_to))

    total = int(session.scalar(select(func.count()).select_from(Feedback).where(*filters)) or 0)
    rows = session.execute(
        select(Feedback, Message, User)
        .join(Message, Feedback.message_id == Message.id)
        .join(User, Feedback.employee_id == User.id)
        .where(*filters)
        .order_by(Feedback.created_at.desc(), Feedback.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    items: list[AdminFeedbackItem] = []
    for fb, msg, emp in rows:
        excerpt = msg.content if len(msg.content) <= 240 else msg.content[:237].rstrip() + "..."
        items.append(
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
    return AdminFeedbackListResponse(items=items, total=total)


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
    """Review provider token consumption, latencies, and request statuses."""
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
        select(UsageEvent, User)
        .join(User, UsageEvent.employee_id == User.id)
        .where(*filters)
        .order_by(UsageEvent.created_at.desc(), UsageEvent.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    items = [
        AdminUsageEventOut(
            id=ev.id,
            employee_id=emp.id,
            employee_email=emp.email,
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
        for ev, emp in rows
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
