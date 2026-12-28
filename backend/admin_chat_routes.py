"""Protected Admin Review APIs with lazy single-tenant routing & audit logging (Phase 23/34)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
import logging
from typing import TypeVar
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
    AdminTenantAuditFailure,
    AdminUsageEventOut,
    AdminUsageResponse,
    AdminUsageSummary,
)
from backend.database import get_db_session
from backend.models import AuditLog, EmployeeTenantDatabase, UsageEvent, User
from backend.security import ensure_utc, sanitize_audit_metadata
from backend.tenant_models import TenantConversation, TenantFeedback, TenantMessage
from backend.tenant_router import TenantClientManager, TenantClients


logger = logging.getLogger("tinylm.admin_chat")
_T = TypeVar("_T")
admin_chat_router = APIRouter(prefix="/api/admin", tags=["admin-chat-review"])


def _require_tenant_manager(request: Request) -> TenantClientManager:
    manager: TenantClientManager | None = getattr(request.app.state, "tenant_client_manager", None)
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tenant router is unavailable.",
        )
    return manager


@contextmanager
def _lease_single_tenant(
    manager: TenantClientManager,
    control_session: Session,
    *,
    employee_id: uuid.UUID,
) -> Iterator[TenantClients]:
    with manager.lease_for_employee(
        control_session,
        employee_id=employee_id,
        allow_suspended=True,
    ) as clients:
        yield clients


def _resolve_target_employees(
    control_session: Session,
    *,
    employee_id: uuid.UUID | None = None,
    tenant_limit: int = 50,
    tenant_offset: int = 0,
    hint_employee_id: uuid.UUID | None = None,
) -> tuple[list[User], int]:
    """Resolve target ready tenant accounts and total ready tenant count in scope."""
    ready_filter = (
        EmployeeTenantDatabase.provisioning_status == "ready",
        EmployeeTenantDatabase.encrypted_connection_uri.is_not(None),
    )
    count_stmt = (
        select(func.count())
        .select_from(User)
        .join(EmployeeTenantDatabase, EmployeeTenantDatabase.employee_id == User.id)
        .where(*ready_filter)
    )
    stmt = (
        select(User)
        .join(EmployeeTenantDatabase, EmployeeTenantDatabase.employee_id == User.id)
        .where(*ready_filter)
        .order_by(User.created_at.asc(), User.id.asc())
    )
    if employee_id is not None:
        count_stmt = count_stmt.where(User.id == employee_id)
        stmt = stmt.where(User.id == employee_id)
    else:
        stmt = stmt.limit(tenant_limit).offset(tenant_offset)

    total_ready = int(control_session.scalar(count_stmt) or 0)
    if employee_id is not None and total_ready == 0:
        unready_tenant = control_session.scalar(
            select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == employee_id)
        )
        if unready_tenant is not None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Target employee tenant database is not provisioned yet.",
            )
        return [], 0

    employees = list(control_session.scalars(stmt).all())
    if hint_employee_id is not None and employee_id is None:
        hinted = control_session.scalar(
            select(User)
            .join(EmployeeTenantDatabase, EmployeeTenantDatabase.employee_id == User.id)
            .where(User.id == hint_employee_id, *ready_filter)
        )
        if hinted is not None:
            employees = [hinted] + [u for u in employees if u.id != hinted.id]
    return employees, total_ready


def _scan_tenant_audit(
    *,
    manager: TenantClientManager,
    session: Session,
    employees: list[User],
    allow_partial: bool,
    audit_label: str,
    per_tenant_fn: Callable[[User, Session], tuple[list[_T], int]],
) -> tuple[list[_T], int, int, list[AdminTenantAuditFailure]]:
    """Query each target tenant DB lazily; fail closed with 503 on errors unless allow_partial=True."""
    collected: list[_T] = []
    total_matching = 0
    tenants_scanned = 0
    failed_employees: list[AdminTenantAuditFailure] = []

    for emp in employees:
        try:
            with _lease_single_tenant(manager, session, employee_id=emp.id) as clients:
                with clients.session_factory() as t_sess:
                    rows, tenant_count = per_tenant_fn(emp, t_sess)
                    collected.extend(rows)
                    total_matching += tenant_count
                    tenants_scanned += 1
            session.commit()
        except Exception as exc:
            session.rollback()
            logger.warning(
                "Admin %s audit failed for employee %s (%s).",
                audit_label,
                emp.id,
                type(exc).__name__,
            )
            failed_employees.append(
                AdminTenantAuditFailure(
                    employee_id=emp.id,
                    employee_email=emp.email,
                    error_type=type(exc).__name__,
                )
            )

    if failed_employees and not allow_partial:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"{audit_label.capitalize()} audit incomplete: {len(failed_employees)} of "
                f"{len(employees)} employee tenant database(s) are unavailable. "
                "Retry or pass allow_partial=true for partial results."
            ),
        )
    return collected, total_matching, tenants_scanned, failed_employees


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
    tenant_limit: int = Query(default=50, ge=1, le=100),
    tenant_offset: int = Query(default=0, ge=0),
    allow_partial: bool = Query(default=False),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminConversationListResponse:
    """List employee conversations lazily one tenant DB at a time for authorized admin audit."""
    manager = _require_tenant_manager(request)
    employees, total_ready = _resolve_target_employees(
        session,
        employee_id=employee_id,
        tenant_limit=tenant_limit,
        tenant_offset=tenant_offset,
    )
    session.commit()

    def _query_tenant_conversations(emp: User, t_sess: Session) -> tuple[list[AdminConversationSummary], int]:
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

        tenant_total = int(
            t_sess.scalar(select(func.count()).select_from(TenantConversation).where(*filters)) or 0
        )
        message_count_query = (
            select(func.count(TenantMessage.id))
            .where(TenantMessage.conversation_id == TenantConversation.id)
            .correlate(TenantConversation)
            .scalar_subquery()
        )
        rows = t_sess.execute(
            select(TenantConversation, message_count_query.label("message_count"))
            .where(*filters)
            .order_by(TenantConversation.updated_at.desc(), TenantConversation.id.desc())
            .limit(limit + offset)
        ).all()
        items: list[AdminConversationSummary] = []
        for conv, message_count in rows:
            items.append(
                AdminConversationSummary(
                    id=conv.id,
                    employee_id=emp.id,
                    employee_email=emp.email,
                    employee_name=emp.full_name,
                    title=conv.title,
                    message_count=int(message_count or 0),
                    created_at=conv.created_at,
                    updated_at=conv.updated_at,
                    deleted_at=conv.deleted_at,
                )
            )
        return items, tenant_total

    collected, total_matching, tenants_scanned, failed_employees = _scan_tenant_audit(
        manager=manager,
        session=session,
        employees=employees,
        allow_partial=allow_partial,
        audit_label="conversation",
        per_tenant_fn=_query_tenant_conversations,
    )

    collected.sort(key=lambda item: (ensure_utc(item.updated_at), str(item.id)), reverse=True)
    has_more_tenants = employee_id is None and (tenant_offset + len(employees)) < total_ready
    return AdminConversationListResponse(
        items=collected[offset : offset + limit],
        total=total_matching,
        partial=bool(failed_employees),
        tenant_total=total_ready,
        tenants_scanned=tenants_scanned,
        has_more_tenants=has_more_tenants,
        failed_employee_count=len(failed_employees),
        failed_employees=failed_employees,
    )


@admin_chat_router.get("/conversations/{conversation_id}", response_model=AdminConversationDetailResponse)
def admin_get_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    employee_id: uuid.UUID | None = Query(default=None),
    tenant_limit: int = Query(default=50, ge=1, le=200),
    tenant_offset: int = Query(default=0, ge=0),
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminConversationDetailResponse:
    """Inspect a full conversation via lazy single-tenant routing and record a redacted audit event."""
    manager = _require_tenant_manager(request)

    hint_emp_id = (
        session.scalar(
            select(UsageEvent.employee_id)
            .where(UsageEvent.conversation_id == conversation_id)
            .limit(1)
        )
        if employee_id is None
        else None
    )
    employees, _ = _resolve_target_employees(
        session,
        employee_id=employee_id,
        tenant_limit=tenant_limit,
        tenant_offset=tenant_offset,
        hint_employee_id=hint_emp_id,
    )
    session.commit()

    failed_count = 0
    for emp in employees:
        try:
            with _lease_single_tenant(manager, session, employee_id=emp.id) as clients:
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
                        detail = AdminConversationDetailResponse(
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
                        session.add(
                            AuditLog(
                                actor_user_id=admin_user.id,
                                action="admin.conversation_viewed",
                                target_type="conversation",
                                target_id=str(conv.id),
                                metadata_json=sanitize_audit_metadata(
                                    {"employee_id": str(emp.id)}
                                ),
                            )
                        )
                        session.commit()
                        return detail
            session.commit()
        except Exception as exc:
            session.rollback()
            failed_count += 1
            logger.warning(
                "Admin conversation detail lookup failed for employee %s (%s).",
                emp.id,
                type(exc).__name__,
            )
            continue

    if failed_count > 0:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"Conversation audit lookup incomplete: {failed_count} of {len(employees)} "
                "employee tenant database(s) are unavailable."
            ),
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
    tenant_limit: int = Query(default=50, ge=1, le=100),
    tenant_offset: int = Query(default=0, ge=0),
    allow_partial: bool = Query(default=False),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminFeedbackListResponse:
    """Review employee feedback lazily one tenant DB at a time via authorized tenant routing."""
    if rating is not None and rating not in {"helpful", "unhelpful"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid rating filter; must be 'helpful' or 'unhelpful'.",
        )

    manager = _require_tenant_manager(request)
    employees, total_ready = _resolve_target_employees(
        session,
        employee_id=employee_id,
        tenant_limit=tenant_limit,
        tenant_offset=tenant_offset,
    )
    session.commit()

    def _query_tenant_feedback(emp: User, t_sess: Session) -> tuple[list[AdminFeedbackItem], int]:
        filters = [TenantFeedback.employee_id == emp.id]
        if rating is not None:
            filters.append(TenantFeedback.rating == rating)
        if date_from is not None:
            filters.append(TenantFeedback.created_at >= ensure_utc(date_from))
        if date_to is not None:
            filters.append(TenantFeedback.created_at <= ensure_utc(date_to))

        tenant_total = int(
            t_sess.scalar(
                select(func.count())
                .select_from(TenantFeedback)
                .join(TenantMessage, TenantFeedback.message_id == TenantMessage.id)
                .where(*filters)
            )
            or 0
        )
        rows = t_sess.execute(
            select(TenantFeedback, TenantMessage)
            .join(TenantMessage, TenantFeedback.message_id == TenantMessage.id)
            .where(*filters)
            .order_by(TenantFeedback.created_at.desc(), TenantFeedback.id.desc())
            .limit(limit + offset)
        ).all()
        items: list[AdminFeedbackItem] = []
        for fb, msg in rows:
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
        return items, tenant_total

    collected, total_matching, tenants_scanned, failed_employees = _scan_tenant_audit(
        manager=manager,
        session=session,
        employees=employees,
        allow_partial=allow_partial,
        audit_label="feedback",
        per_tenant_fn=_query_tenant_feedback,
    )

    collected.sort(key=lambda item: (ensure_utc(item.created_at), str(item.id)), reverse=True)
    has_more_tenants = employee_id is None and (tenant_offset + len(employees)) < total_ready
    return AdminFeedbackListResponse(
        items=collected[offset : offset + limit],
        total=total_matching,
        partial=bool(failed_employees),
        tenant_total=total_ready,
        tenants_scanned=tenants_scanned,
        has_more_tenants=has_more_tenants,
        failed_employee_count=len(failed_employees),
        failed_employees=failed_employees,
    )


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
