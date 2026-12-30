"""Protected Admin Employee Approval, Activation Code & Lifecycle APIs (Phase 24)."""

from __future__ import annotations

from datetime import timedelta
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.auth_dependencies import require_admin
from backend.auth_routes import MAX_ACTIVATION_FAILED_ATTEMPTS, _record_audit
from backend.auth_schemas import (
    AdminEmployeeApproveRequest,
    AdminEmployeeApproveResponse,
    AdminEmployeeListResponse,
    AdminEmployeeOffboardRequest,
    AdminEmployeeRecord,
    DataDeletionCountsOut,
    EmployeeLifecycleStatusLiteral,
)
from backend.config import BackendSettings
from backend.database import get_db_session
from backend.deletion_service import TenantDataPurgeUnavailableError, offboard_employee_permanently
from backend.models import Invitation, RefreshToken, User, utcnow
from backend.tenant_provisioning_service import TenantProvisioningService
from backend.security import (
    ensure_utc,
    generate_activation_code,
    generate_secure_token,
    hash_activation_code,
)


admin_employee_router = APIRouter(prefix="/api/admin/employees", tags=["admin-employees"])


def _derive_invitation_status(inv: Invitation, now) -> EmployeeLifecycleStatusLiteral:
    if inv.revoked_at is not None:
        return "revoked"
    if inv.locked_at is not None or inv.failed_attempts >= MAX_ACTIVATION_FAILED_ATTEMPTS:
        return "locked"
    if ensure_utc(inv.expires_at) <= now:
        return "expired"
    return "pending_activation"


def _user_to_employee_record(user: User) -> AdminEmployeeRecord:
    status_val: EmployeeLifecycleStatusLiteral = "active" if user.is_active else "suspended"
    return AdminEmployeeRecord(
        id=f"user:{user.id}",
        user_id=user.id,
        invitation_id=None,
        email=user.email,
        full_name=user.full_name,
        status=status_val,
        is_active=user.is_active,
        has_activation_code=False,
        expires_at=None,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


def _invitation_to_employee_record(inv: Invitation, now) -> AdminEmployeeRecord:
    inv_status = _derive_invitation_status(inv, now)
    return AdminEmployeeRecord(
        id=f"inv:{inv.id}",
        user_id=None,
        invitation_id=inv.id,
        email=inv.email,
        full_name=None,
        status=inv_status,
        is_active=False,
        has_activation_code=bool(inv.activation_code_hash),
        expires_at=ensure_utc(inv.expires_at),
        created_at=inv.created_at,
        last_login_at=None,
    )


@admin_employee_router.get("", response_model=AdminEmployeeListResponse)
def list_employees(
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminEmployeeListResponse:
    """List registered employees alongside pending/expired/revoked employee approvals."""
    valid_statuses = {"active", "suspended", "pending_activation", "expired", "revoked", "locked"}
    if status_filter is not None and status_filter not in valid_statuses:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid employee status filter.",
        )

    now = utcnow()
    records: list[AdminEmployeeRecord] = []
    registered_emails: set[str] = set()

    users = session.scalars(
        select(User).where(User.role == "employee").order_by(User.created_at.desc())
    ).all()
    for u in users:
        registered_emails.add(u.email.lower())
        records.append(_user_to_employee_record(u))

    # Show latest invitation per non-registered email cleanly.
    invitations = session.scalars(
        select(Invitation)
        .where(Invitation.accepted_at.is_(None))
        .order_by(Invitation.created_at.desc())
    ).all()
    seen_invite_emails: set[str] = set()
    for inv in invitations:
        em_lower = inv.email.lower()
        if em_lower in registered_emails or em_lower in seen_invite_emails:
            continue
        seen_invite_emails.add(em_lower)
        records.append(_invitation_to_employee_record(inv, now))

    if status_filter is not None:
        records = [r for r in records if r.status == status_filter]
    if search and search.strip():
        needle = search.strip().lower()
        records = [
            r
            for r in records
            if needle in r.email.lower() or (r.full_name is not None and needle in r.full_name.lower())
        ]

    records.sort(key=lambda r: r.created_at, reverse=True)
    total = len(records)
    return AdminEmployeeListResponse(
        items=records[offset : offset + limit],
        total=total,
    )


def _issue_invitation_for_email(
    session: Session,
    *,
    email: str,
    admin_user: User,
    settings: BackendSettings,
    allow_replace_pending: bool = False,
) -> AdminEmployeeApproveResponse:
    """Create a unique hashed single-use activation code for an email while blocking duplicate active invites."""
    existing_user = session.scalar(select(User).where(User.email == email))
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account already exists for this email address.",
        )

    now = utcnow()
    existing_pending = session.scalar(
        select(Invitation).where(
            Invitation.email == email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
    )
    if existing_pending is not None:
        is_locked = (
            existing_pending.locked_at is not None
            or existing_pending.failed_attempts >= MAX_ACTIVATION_FAILED_ATTEMPTS
        )
        if not allow_replace_pending and not is_locked and ensure_utc(existing_pending.expires_at) > now:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An active invitation already exists for this email. Revoke or regenerate it instead.",
            )
        existing_pending.revoked_at = now
        session.flush()

    _, internal_token_hash = generate_secure_token(32)
    raw_code = generate_activation_code()
    code_hash = hash_activation_code(email, raw_code)
    expires_at = now + timedelta(hours=settings.invitation_token_expire_hours)

    invitation = Invitation(
        email=email,
        token_hash=internal_token_hash,
        activation_code_hash=code_hash,
        failed_attempts=0,
        invited_by=admin_user.id,
        expires_at=expires_at,
    )
    session.add(invitation)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active invitation already exists for this email.",
        ) from exc

    _record_audit(
        session,
        action="employee.approved_with_code",
        actor_user_id=admin_user.id,
        target_type="invitation",
        target_id=str(invitation.id),
        metadata={"employee_email": invitation.email},
    )
    session.commit()

    return AdminEmployeeApproveResponse(
        employee=_invitation_to_employee_record(invitation, now),
        activation_code=raw_code,
        expires_at=expires_at,
        notice=(
            "Copy and share this one-time activation code securely now. Only a cryptographic hash is "
            "stored, so the plain code cannot be viewed again."
        ),
    )


@admin_employee_router.post(
    "/invitations",
    response_model=AdminEmployeeApproveResponse,
    status_code=status.HTTP_201_CREATED,
)
def generate_employee_invitation(
    request: Request,
    body: AdminEmployeeApproveRequest,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminEmployeeApproveResponse:
    """Issue a unique hashed one-time activation invitation immediately for an employee email."""
    return _issue_invitation_for_email(
        session,
        email=body.email,
        admin_user=admin_user,
        settings=request.app.state.settings,
    )


@admin_employee_router.post(
    "/approve",
    response_model=AdminEmployeeApproveResponse,
    status_code=status.HTTP_201_CREATED,
)
def approve_employee(
    request: Request,
    body: AdminEmployeeApproveRequest,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminEmployeeApproveResponse:
    """Backward-compatible alias issuing a hashed one-time employee activation code."""
    return _issue_invitation_for_email(
        session,
        email=body.email,
        admin_user=admin_user,
        settings=request.app.state.settings,
    )


@admin_employee_router.post(
    "/invitations/{invitation_id}/regenerate",
    response_model=AdminEmployeeApproveResponse,
    status_code=status.HTTP_201_CREATED,
)
def regenerate_employee_invitation(
    request: Request,
    invitation_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminEmployeeApproveResponse:
    """Replace a pending, expired, or locked invitation with a fresh hashed one-time activation code."""
    inv = session.scalar(select(Invitation).where(Invitation.id == invitation_id))
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation record not found.")
    if inv.accepted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This invitation has already been activated.",
        )

    return _issue_invitation_for_email(
        session,
        email=inv.email,
        admin_user=admin_user,
        settings=request.app.state.settings,
        allow_replace_pending=True,
    )


@admin_employee_router.post("/invitations/{invitation_id}/revoke", response_model=AdminEmployeeRecord)
def revoke_employee_activation(
    invitation_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminEmployeeRecord:
    """Revoke an unused pending employee activation code."""
    inv = session.scalar(select(Invitation).where(Invitation.id == invitation_id))
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activation record not found.")
    if inv.accepted_at is not None or inv.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Activation code is no longer active.")

    now = utcnow()
    inv.revoked_at = now
    _record_audit(
        session,
        action="employee.activation_revoked",
        actor_user_id=admin_user.id,
        target_type="invitation",
        target_id=str(inv.id),
        metadata={"employee_email": inv.email},
    )
    session.commit()
    return _invitation_to_employee_record(inv, now)


@admin_employee_router.post("/{user_id}/suspend", response_model=AdminEmployeeRecord)
def suspend_employee(
    user_id: uuid.UUID,
    request: Request,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminEmployeeRecord:
    """Suspend an active employee account and revoke all active refresh sessions immediately."""
    emp = session.scalar(select(User).where(User.id == user_id, User.role == "employee"))
    if emp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")
    if not emp.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Employee is already suspended.")

    now = utcnow()
    emp.is_active = False
    emp.token_version = int(emp.token_version) + 1
    emp.updated_at = now
    session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == emp.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    # Block tenant DB access without deleting the Neon project or stored employee data.
    TenantProvisioningService.suspend_tenant_access(session, employee_id=emp.id, now=now)
    _record_audit(
        session,
        action="employee.suspended",
        actor_user_id=admin_user.id,
        target_type="user",
        target_id=str(emp.id),
        metadata={"employee_email": emp.email},
    )
    session.commit()

    tenant_manager = getattr(request.app.state, "tenant_client_manager", None)
    if tenant_manager is not None and hasattr(tenant_manager, "evict_tenant"):
        tenant_manager.evict_tenant(emp.id)

    return _user_to_employee_record(emp)


@admin_employee_router.post("/{user_id}/reactivate", response_model=AdminEmployeeRecord)
def reactivate_employee(
    user_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminEmployeeRecord:
    """Restore a suspended employee account to active access."""
    emp = session.scalar(select(User).where(User.id == user_id, User.role == "employee"))
    if emp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")
    if emp.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Employee is already active.")

    now = utcnow()
    emp.is_active = True
    emp.updated_at = now
    TenantProvisioningService.reactivate_tenant_access(session, employee_id=emp.id, now=now)
    _record_audit(
        session,
        action="employee.reactivated",
        actor_user_id=admin_user.id,
        target_type="user",
        target_id=str(emp.id),
        metadata={"employee_email": emp.email},
    )
    session.commit()
    return _user_to_employee_record(emp)


@admin_employee_router.post("/{user_id}/offboard", response_model=DataDeletionCountsOut)
def offboard_employee(
    user_id: uuid.UUID,
    request: Request,
    body: AdminEmployeeOffboardRequest | None = None,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> DataDeletionCountsOut:
    """Preview (dry_run=true default) or execute idempotent permanent employee offboarding & data purge."""
    payload = body or AdminEmployeeOffboardRequest()
    settings: BackendSettings = request.app.state.settings
    tenant_manager = getattr(request.app.state, "tenant_client_manager", None)
    prov_service = getattr(request.app.state, "tenant_provisioning_service", None)
    neon_client = (
        (getattr(prov_service, "_neon_client", None) or getattr(prov_service, "neon_client", None))
        if prov_service is not None
        else None
    )

    try:
        summary = offboard_employee_permanently(
            session,
            employee_id=user_id,
            admin_user=admin_user,
            settings=settings,
            tenant_manager=tenant_manager,
            neon_client=neon_client,
            dry_run=payload.dry_run,
            delete_neon_project=payload.delete_neon_project,
            anonymize_audit_metadata=payload.anonymize_audit_metadata,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except TenantDataPurgeUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Employee tenant data store is unavailable; offboarding was paused safely. Retry after restoring access.",
        ) from exc

    return DataDeletionCountsOut(**summary.to_dict())
