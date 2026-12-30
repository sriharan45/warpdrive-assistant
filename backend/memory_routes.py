"""Authenticated Employee Memory CRUD & Inspection APIs routed per tenant DB (Phase 34)."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.auth_dependencies import get_current_user
from backend.config import BackendSettings
from backend.database import get_db_session
from backend.memory_schemas import (
    MemoryCreateRequest,
    MemoryDeleteResponse,
    MemoryListResponse,
    MemoryRecordOut,
    MemoryUpdateRequest,
)
from backend.memory_budget import memory_api_budget_available, record_memory_api_usage
from backend.memory_service import MemoryItem, resolve_current_date_iso
from backend.models import User
from backend.temporary_memory_service import TemporaryMemoryItem, TemporaryMemoryService
from backend.tenant_router import (
    TenantAccessSuspendedError,
    TenantClientManager,
    TenantClients,
    TenantNotProvisionedError,
)

logger = logging.getLogger("tinylm.backend")

memory_router = APIRouter(prefix="/api/memories", tags=["employee-memory"])


def _require_memory_enabled(request: Request) -> BackendSettings:
    settings: BackendSettings = request.app.state.settings
    if not settings.memory_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Employee memory feature is temporarily disabled.",
        )
    return settings


def _enforce_memory_rate_limit(request: Request, user_id: uuid.UUID) -> None:
    limiter = getattr(request.app.state, "memory_rate_limiter", None)
    if limiter is not None:
        allowed, retry_after = limiter.allow_request(f"memory:{user_id}")
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many memory requests. Please wait before retrying.",
                headers={"Retry-After": str(retry_after)},
            )


@contextmanager
def _lease_tenant_clients(
    request: Request,
    control_session: Session,
    employee_id: uuid.UUID,
) -> Iterator[TenantClients]:
    """Acquire an active-use lease on the authenticated employee's tenant DB client."""
    manager: TenantClientManager | None = getattr(request.app.state, "tenant_client_manager", None)
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Employee tenant memory router is unavailable.",
        )
    try:
        with manager.lease_for_employee(control_session, employee_id=employee_id) as tenant:
            yield tenant
    except HTTPException:
        raise
    except TenantAccessSuspendedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Personal memory access is suspended for this account.",
        ) from exc
    except TenantNotProvisionedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Personal memory database is not provisioned yet.",
        ) from exc
    except Exception as exc:
        logger.warning("Failed resolving employee tenant database: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Personal memory database is currently unavailable.",
        ) from exc


def _temp_to_out(item: TemporaryMemoryItem) -> MemoryRecordOut:
    return MemoryRecordOut(
        id=item.id,
        category="temporary",
        content=item.memory_content,
        memory_type=item.memory_type,
        status=item.status,
        recorded_date=item.created_at.date().isoformat(),
        event_at=item.event_at,
        expires_at=item.expires_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _perm_to_out(item: MemoryItem) -> MemoryRecordOut:
    return MemoryRecordOut(
        id=item.id,
        category="permanent",
        content=item.memory,
        memory_type="permanent_fact",
        status="active",
        recorded_date=item.recorded_date,
        event_at=None,
        expires_at=None,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _get_temp_service(request: Request, settings: BackendSettings) -> TemporaryMemoryService:
    svc = getattr(request.app.state, "temporary_memory_service", None)
    if svc is not None:
        return svc
    return TemporaryMemoryService(
        default_retention_days=settings.temporary_memory_default_days,
        default_top_k=settings.temporary_memory_top_k,
        cleanup_on_read=settings.temporary_memory_cleanup_on_read,
    )


@memory_router.get("", response_model=MemoryListResponse)
def list_my_memories(
    request: Request,
    category: Literal["all", "permanent", "temporary"] = Query(default="all"),
    include_expired: bool = Query(default=False),
    include_inactive: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> MemoryListResponse:
    """List the authenticated employee's own permanent and temporary memories from their tenant DB."""
    settings = _require_memory_enabled(request)
    _enforce_memory_rate_limit(request, current_user.id)
    with _lease_tenant_clients(request, session, current_user.id) as tenant:
        records: list[MemoryRecordOut] = []

        if category in {"all", "temporary"}:
            temp_svc = _get_temp_service(request, settings)
            with tenant.session_factory() as tenant_session:
                temp_items = temp_svc.list_memories(
                    tenant_session,
                    employee_id=current_user.id,
                    include_expired=include_expired,
                    include_inactive=include_inactive,
                    limit=limit,
                )
                if temp_svc.cleanup_on_read and not include_expired:
                    tenant_session.commit()
                records.extend(_temp_to_out(item) for item in temp_items)

        if category in {"all", "permanent"}:
            perm_svc = tenant.memory_service
            if perm_svc is not None and hasattr(perm_svc, "list_permanent_memories"):
                try:
                    perm_items = perm_svc.list_permanent_memories(
                        employee_id=str(current_user.id),
                        limit=limit,
                    )
                    records.extend(_perm_to_out(item) for item in perm_items)
                except Exception as exc:
                    logger.warning("Failed to list permanent memories: %s", type(exc).__name__)
                    if category == "permanent":
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Permanent memory store is currently unavailable.",
                        ) from exc

        return MemoryListResponse(memories=records, total=len(records))


@memory_router.post("", response_model=MemoryRecordOut, status_code=status.HTTP_201_CREATED)
def create_my_memory(
    body: MemoryCreateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> MemoryRecordOut:
    """Explicitly save a permanent or temporary memory strictly inside the employee's tenant DB."""
    settings = _require_memory_enabled(request)
    _enforce_memory_rate_limit(request, current_user.id)
    with _lease_tenant_clients(request, session, current_user.id) as tenant:
        if body.category == "temporary":
            temp_svc = _get_temp_service(request, settings)
            with tenant.session_factory() as tenant_session:
                try:
                    created = temp_svc.create_memory(
                        tenant_session,
                        employee_id=current_user.id,
                        memory_content=body.content,
                        memory_type=body.memory_type,
                        duration_days=body.duration_days,
                        event_at=body.event_at,
                    )
                    tenant_session.commit()
                    return _temp_to_out(created)
                except ValueError as exc:
                    tenant_session.rollback()
                    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

        perm_svc = tenant.memory_service
        if perm_svc is None or not hasattr(perm_svc, "add_permanent_memory_explicit"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Permanent memory store is not configured.",
            )
        if not memory_api_budget_available(
            session,
            employee_id=current_user.id,
            per_employee_limit=settings.memory_api_daily_calls_per_employee_limit,
            global_daily_limit=settings.memory_api_daily_calls_global_limit,
        ):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Daily employee-memory API budget has been reached. Try again tomorrow.",
            )
        try:
            item = perm_svc.add_permanent_memory_explicit(
                employee_id=str(current_user.id),
                content=body.content,
                current_date_iso=resolve_current_date_iso(),
                infer=False,
            )
            record_memory_api_usage(
                session,
                employee_id=current_user.id,
                operation="write",
                status="success" if item is not None else "error",
            )
            session.commit()
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("Failed explicit permanent memory create: %s", type(exc).__name__)
            try:
                record_memory_api_usage(
                    session,
                    employee_id=current_user.id,
                    operation="write",
                    status="error",
                )
                session.commit()
            except Exception:
                session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Permanent memory store is currently unavailable.",
            ) from exc

        if item is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Permanent memory could not be persisted.",
            )
        return _perm_to_out(item)


@memory_router.patch("/{memory_id}", response_model=MemoryRecordOut)
def update_my_memory(
    memory_id: str,
    body: MemoryUpdateRequest,
    request: Request,
    category: Literal["permanent", "temporary"] | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> MemoryRecordOut:
    """Update a temporary or permanent memory strictly inside the employee's tenant DB."""
    settings = _require_memory_enabled(request)
    _enforce_memory_rate_limit(request, current_user.id)
    if body.content is None and body.status is None and body.duration_days is None and body.event_at is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At least one field must be provided to update memory.",
        )

    with _lease_tenant_clients(request, session, current_user.id) as tenant:
        temp_svc = _get_temp_service(request, settings)
        if category in {None, "temporary"}:
            try:
                mem_uuid = uuid.UUID(memory_id)
            except ValueError:
                mem_uuid = None
            if mem_uuid is not None:
                with tenant.session_factory() as tenant_session:
                    try:
                        updated = temp_svc.update_memory(
                            tenant_session,
                            employee_id=current_user.id,
                            memory_id=mem_uuid,
                            memory_content=body.content,
                            status=body.status,
                            duration_days=body.duration_days,
                            event_at=body.event_at,
                        )
                    except ValueError as exc:
                        tenant_session.rollback()
                        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
                    if updated is not None:
                        tenant_session.commit()
                        return _temp_to_out(updated)
                if category == "temporary":
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")

        if category in {None, "permanent"}:
            perm_svc = tenant.memory_service
            if perm_svc is not None and hasattr(perm_svc, "update_permanent_memory"):
                if body.content is None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Permanent memory updates require 'content'.",
                    )
                if not memory_api_budget_available(
                    session,
                    employee_id=current_user.id,
                    per_employee_limit=settings.memory_api_daily_calls_per_employee_limit,
                    global_daily_limit=settings.memory_api_daily_calls_global_limit,
                ):
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="Daily employee-memory API budget has been reached. Try again tomorrow.",
                    )
                try:
                    updated_perm = perm_svc.update_permanent_memory(
                        employee_id=str(current_user.id),
                        memory_id=memory_id,
                        text=body.content,
                    )
                    if updated_perm is not None:
                        record_memory_api_usage(
                            session,
                            employee_id=current_user.id,
                            operation="update",
                            status="success",
                        )
                        session.commit()
                except ValueError as exc:
                    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
                except Exception as exc:
                    logger.warning("Failed updating permanent memory: %s", type(exc).__name__)
                    try:
                        record_memory_api_usage(
                            session,
                            employee_id=current_user.id,
                            operation="update",
                            status="error",
                        )
                        session.commit()
                    except Exception:
                        session.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Permanent memory store is currently unavailable.",
                    ) from exc
                if updated_perm is not None:
                    return _perm_to_out(updated_perm)

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")


@memory_router.delete("/{memory_id}", response_model=MemoryDeleteResponse)
def delete_my_memory(
    memory_id: str,
    request: Request,
    category: Literal["permanent", "temporary"] | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> MemoryDeleteResponse:
    """Delete a temporary or permanent memory strictly inside the employee's tenant DB."""
    settings = _require_memory_enabled(request)
    _enforce_memory_rate_limit(request, current_user.id)
    with _lease_tenant_clients(request, session, current_user.id) as tenant:
        temp_svc = _get_temp_service(request, settings)

        if category in {None, "temporary"}:
            try:
                mem_uuid = uuid.UUID(memory_id)
            except ValueError:
                mem_uuid = None
            if mem_uuid is not None:
                with tenant.session_factory() as tenant_session:
                    deleted_temp = temp_svc.delete_memory(
                        tenant_session,
                        employee_id=current_user.id,
                        memory_id=mem_uuid,
                    )
                    if deleted_temp:
                        tenant_session.commit()
                        return MemoryDeleteResponse(deleted=True, id=str(mem_uuid), category="temporary")
                if category == "temporary":
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")

        if category in {None, "permanent"}:
            perm_svc = tenant.memory_service
            if perm_svc is not None and hasattr(perm_svc, "delete_permanent_memory"):
                try:
                    deleted_perm = perm_svc.delete_permanent_memory(
                        employee_id=str(current_user.id),
                        memory_id=memory_id,
                    )
                except Exception as exc:
                    logger.warning("Failed deleting permanent memory: %s", type(exc).__name__)
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Permanent memory store is currently unavailable.",
                    ) from exc
                if deleted_perm:
                    return MemoryDeleteResponse(deleted=True, id=memory_id, category="permanent")

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")
