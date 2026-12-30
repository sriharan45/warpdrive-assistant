"""Auditable employee self-service data deletion and Admin offboarding service (Phase 52)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import logging
import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from backend.config import BackendSettings
from backend.database import create_db_engine, create_session_factory
from backend.models import (
    AuditLog,
    Conversation,
    EmployeeTenantDatabase,
    Feedback,
    Invitation,
    Message,
    MessageCitation,
    RefreshToken,
    TenantProvisioningJob,
    UsageEvent,
    User,
    utcnow,
)
from backend.security import sanitize_audit_metadata
from backend.tenant_crypto import decrypt_tenant_uri
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION, apply_tenant_migrations, get_tenant_schema_version
from backend.tenant_models import (
    TenantConversation,
    TenantFeedback,
    TenantMessage,
    TenantMessageCitation,
    TenantPermanentMemory,
    TenantPrivateConversationNote,
    TenantTemporaryMemory,
)
from backend.tenant_router import TenantClientManager


logger = logging.getLogger("tinylm.deletion")


class TenantDataPurgeUnavailableError(RuntimeError):
    """Raised when tenant data exists but its database cannot be reached for a safe purge."""


@dataclass
class DeletionSummary:
    dry_run: bool
    already_deleted: bool
    employee_id: uuid.UUID
    conversations: int = 0
    messages: int = 0
    citations: int = 0
    feedback: int = 0
    permanent_memories: int = 0
    temporary_memories: int = 0
    private_notes: int = 0
    usage_events: int = 0
    refresh_tokens: int = 0
    invitations: int = 0
    tenant_provisioning_jobs: int = 0
    tenant_mappings: int = 0
    neon_project_id: str | None = None
    neon_project_deleted: bool = False

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _count_or_purge_tenant_db(
    tenant_session: Session,
    *,
    employee_id: uuid.UUID,
    dry_run: bool,
) -> dict[str, int]:
    """Count or permanently purge all employee records inside an isolated tenant DB."""
    conv_ids = list(
        tenant_session.scalars(
            select(TenantConversation.id).where(TenantConversation.employee_id == employee_id)
        ).all()
    )
    msg_ids: list[uuid.UUID] = []
    if conv_ids:
        msg_ids = list(
            tenant_session.scalars(
                select(TenantMessage.id).where(TenantMessage.conversation_id.in_(conv_ids))
            ).all()
        )

    counts = {
        "conversations": len(conv_ids),
        "messages": len(msg_ids),
        "citations": int(
            tenant_session.scalar(
                select(func.count())
                .select_from(TenantMessageCitation)
                .where(TenantMessageCitation.message_id.in_(msg_ids))
            )
            or 0
        )
        if msg_ids
        else 0,
        "feedback": int(
            tenant_session.scalar(
                select(func.count())
                .select_from(TenantFeedback)
                .where(TenantFeedback.employee_id == employee_id)
            )
            or 0
        ),
        "permanent_memories": int(
            tenant_session.scalar(
                select(func.count())
                .select_from(TenantPermanentMemory)
                .where(TenantPermanentMemory.employee_id == employee_id)
            )
            or 0
        ),
        "temporary_memories": int(
            tenant_session.scalar(
                select(func.count())
                .select_from(TenantTemporaryMemory)
                .where(TenantTemporaryMemory.employee_id == employee_id)
            )
            or 0
        ),
        "private_notes": int(
            tenant_session.scalar(
                select(func.count())
                .select_from(TenantPrivateConversationNote)
                .where(TenantPrivateConversationNote.employee_id == employee_id)
            )
            or 0
        ),
    }
    if dry_run:
        return counts

    tenant_session.execute(delete(TenantFeedback).where(TenantFeedback.employee_id == employee_id))
    if msg_ids:
        tenant_session.execute(
            delete(TenantMessageCitation).where(TenantMessageCitation.message_id.in_(msg_ids))
        )
        tenant_session.execute(delete(TenantMessage).where(TenantMessage.id.in_(msg_ids)))
    if conv_ids:
        tenant_session.execute(delete(TenantConversation).where(TenantConversation.id.in_(conv_ids)))
    tenant_session.execute(
        delete(TenantPrivateConversationNote).where(TenantPrivateConversationNote.employee_id == employee_id)
    )
    tenant_session.execute(
        delete(TenantTemporaryMemory).where(TenantTemporaryMemory.employee_id == employee_id)
    )
    tenant_session.execute(
        delete(TenantPermanentMemory).where(TenantPermanentMemory.employee_id == employee_id)
    )
    tenant_session.commit()
    return counts


def _apply_tenant_step(
    control_session: Session,
    *,
    employee_id: uuid.UUID,
    settings: BackendSettings,
    tenant_manager: TenantClientManager | None,
    dry_run: bool,
) -> tuple[dict[str, int], str | None]:
    mapping = control_session.scalar(
        select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == employee_id)
    )
    if mapping is None:
        return (
            {
                "conversations": 0,
                "messages": 0,
                "citations": 0,
                "feedback": 0,
                "permanent_memories": 0,
                "temporary_memories": 0,
                "private_notes": 0,
            },
            None,
        )

    neon_project_id = mapping.neon_project_id
    if not mapping.encrypted_connection_uri:
        # Never report a successful zero-count purge when the tenant DB still exists
        # but its connection material is missing. Offboarding must remain retryable.
        raise TenantDataPurgeUnavailableError(
            "Employee tenant database connection is unavailable; data purge was not performed."
        )

    if not dry_run and tenant_manager is not None:
        tenant_manager.evict_tenant(employee_id)

    raw_uri = decrypt_tenant_uri(
        mapping.encrypted_connection_uri,
        encryption_key=settings.tenant_secret_encryption_key,
        employee_id=employee_id,
    )
    eng = create_db_engine(raw_uri)
    try:
        if dry_run:
            # A preview must be read-only: do not create extensions, tables, or migration rows.
            # If the tenant schema is not already current, refuse to present incomplete counts.
            try:
                tenant_schema_version = get_tenant_schema_version(raw_uri, engine=eng)
            except Exception as exc:
                raise TenantDataPurgeUnavailableError(
                    "Employee tenant schema cannot be inspected without migration; dry-run was not performed."
                ) from exc
            if tenant_schema_version != LATEST_TENANT_SCHEMA_VERSION:
                raise TenantDataPurgeUnavailableError(
                    "Employee tenant schema requires migration; dry-run was not performed to avoid changing data."
                )
        else:
            apply_tenant_migrations(raw_uri, engine=eng)
        with create_session_factory(eng)() as ts:
            counts = _count_or_purge_tenant_db(ts, employee_id=employee_id, dry_run=dry_run)
        return counts, neon_project_id
    finally:
        eng.dispose()
        if not dry_run and tenant_manager is not None:
            tenant_manager.evict_tenant(employee_id)


def purge_employee_self_service_data(
    control_session: Session,
    *,
    employee: User,
    settings: BackendSettings,
    tenant_manager: TenantClientManager | None,
    dry_run: bool = True,
) -> DeletionSummary:
    """Preview or permanently purge an employee's tenant conversations, citations, feedback, and memories."""
    tenant_counts, neon_project_id = _apply_tenant_step(
        control_session,
        employee_id=employee.id,
        settings=settings,
        tenant_manager=tenant_manager,
        dry_run=dry_run,
    )
    if not dry_run:
        control_session.add(
            AuditLog(
                actor_user_id=employee.id,
                action="employee.self_data_purged",
                target_type="user",
                target_id=str(employee.id),
                metadata_json=sanitize_audit_metadata(tenant_counts),
            )
        )
        control_session.commit()

    return DeletionSummary(
        dry_run=dry_run,
        already_deleted=False,
        employee_id=employee.id,
        neon_project_id=neon_project_id,
        **tenant_counts,
    )


def _attempt_neon_project_deletion(
    control_session: Session,
    *,
    employee_id: uuid.UUID,
    neon_client,
) -> tuple[str | None, bool]:
    """Retry a durable post-offboarding Neon deletion record without tenant credentials."""
    deletion_event = control_session.scalar(
        select(AuditLog)
        .where(
            AuditLog.action == "employee.neon_project_deletion",
            AuditLog.target_id == str(employee_id),
        )
        .order_by(AuditLog.created_at.desc())
    )
    if deletion_event is None:
        return None, False

    metadata = dict(deletion_event.metadata_json or {})
    project_id = str(metadata.get("neon_project_id") or "").strip()
    if not project_id:
        return None, False
    if metadata.get("status") == "completed":
        return project_id, bool(metadata.get("deleted", False))

    delete_method = getattr(neon_client, "delete_project", None)
    if not callable(delete_method):
        return project_id, False

    if metadata.get("status") != "pending":
        metadata["status"] = "pending"
        deletion_event.metadata_json = metadata
        try:
            control_session.commit()
        except Exception as exc:
            control_session.rollback()
            logger.warning(
                "Neon project offboarding cleanup remains pending (%s)",
                type(exc).__name__,
            )
            return project_id, False

    try:
        deleted = bool(delete_method(project_id))
    except Exception as exc:
        control_session.rollback()
        logger.warning(
            "Neon project offboarding cleanup remains pending (%s)",
            type(exc).__name__,
        )
        return project_id, False

    metadata = dict(deletion_event.metadata_json or {})
    metadata.update({"status": "completed", "deleted": deleted})
    deletion_event.metadata_json = metadata
    try:
        control_session.commit()
    except Exception as exc:
        control_session.rollback()
        logger.warning(
            "Neon project deletion completed but audit acknowledgement remains pending (%s)",
            type(exc).__name__,
        )
        return project_id, False
    return project_id, deleted


def offboard_employee_permanently(
    control_session: Session,
    *,
    employee_id: uuid.UUID,
    admin_user: User,
    settings: BackendSettings,
    tenant_manager: TenantClientManager | None,
    neon_client=None,
    dry_run: bool = True,
    delete_neon_project: bool = False,
    anonymize_audit_metadata: bool = True,
) -> DeletionSummary:
    """Preview or permanently offboard an employee across tenant DB, control-plane DB, and optional Neon project."""
    emp = control_session.scalar(select(User).where(User.id == employee_id))
    if emp is not None and emp.role != "employee":
        raise ValueError("Permanent employee offboarding applies only to employee accounts.")

    if emp is None:
        neon_project_id = None
        neon_deleted = False
        if not dry_run:
            # The durable audit record itself proves an admin requested Neon
            # cleanup earlier; retries must not depend on resending that flag.
            neon_project_id, neon_deleted = _attempt_neon_project_deletion(
                control_session,
                employee_id=employee_id,
                neon_client=neon_client,
            )
        return DeletionSummary(
            dry_run=dry_run,
            already_deleted=True,
            employee_id=employee_id,
            neon_project_id=neon_project_id,
            neon_project_deleted=neon_deleted,
        )

    if dry_run:
        tenant_counts, neon_project_id = _apply_tenant_step(
            control_session,
            employee_id=emp.id,
            settings=settings,
            tenant_manager=tenant_manager,
            dry_run=True,
        )
    else:
        # Stage 1: suspend access durably before touching either database. If a
        # later tenant/Neon operation fails, the employee remains locked out and
        # an administrator can safely retry the idempotent offboarding request.
        emp.is_active = False
        emp.token_version = int(emp.token_version) + 1
        control_session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == emp.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        )
        control_session.commit()

        # Stage 2: purge the isolated tenant database. Failure leaves the
        # control-plane account suspended; a retry resumes this idempotent step.
        tenant_counts, neon_project_id = _apply_tenant_step(
            control_session,
            employee_id=emp.id,
            settings=settings,
            tenant_manager=tenant_manager,
            dry_run=False,
        )

    usage_count = int(
        control_session.scalar(select(func.count()).select_from(UsageEvent).where(UsageEvent.employee_id == emp.id))
        or 0
    )
    token_count = int(
        control_session.scalar(select(func.count()).select_from(RefreshToken).where(RefreshToken.user_id == emp.id))
        or 0
    )
    invite_count = int(
        control_session.scalar(select(func.count()).select_from(Invitation).where(Invitation.email == emp.email))
        or 0
    )
    job_count = int(
        control_session.scalar(
            select(func.count()).select_from(TenantProvisioningJob).where(TenantProvisioningJob.employee_id == emp.id)
        )
        or 0
    )
    mapping_count = int(
        control_session.scalar(
            select(func.count()).select_from(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == emp.id)
        )
        or 0
    )

    if dry_run:
        return DeletionSummary(
            dry_run=True,
            already_deleted=False,
            employee_id=emp.id,
            usage_events=usage_count,
            refresh_tokens=token_count,
            invitations=invite_count,
            tenant_provisioning_jobs=job_count,
            tenant_mappings=mapping_count,
            neon_project_id=neon_project_id,
            neon_project_deleted=False,
            **tenant_counts,
        )

    # Stage 3: record external Neon cleanup for retry. The project is deleted
    # only after the control-plane purge commits, so a DB failure can never leave
    # a surviving employee mapping pointing at an already-deleted Neon project.
    neon_deleted = False

    # Clear legacy central tables if any historical pre-Phase-34 rows belong to this employee.
    legacy_conv_ids = list(
        control_session.scalars(select(Conversation.id).where(Conversation.employee_id == emp.id)).all()
    )
    legacy_msg_ids: list[uuid.UUID] = []
    if legacy_conv_ids:
        legacy_msg_ids = list(
            control_session.scalars(select(Message.id).where(Message.conversation_id.in_(legacy_conv_ids))).all()
        )
    control_session.execute(delete(Feedback).where(Feedback.employee_id == emp.id))
    if legacy_msg_ids:
        control_session.execute(delete(MessageCitation).where(MessageCitation.message_id.in_(legacy_msg_ids)))
        control_session.execute(delete(Message).where(Message.id.in_(legacy_msg_ids)))
    if legacy_conv_ids:
        control_session.execute(delete(Conversation).where(Conversation.id.in_(legacy_conv_ids)))

    control_session.execute(delete(UsageEvent).where(UsageEvent.employee_id == emp.id))
    control_session.execute(delete(RefreshToken).where(RefreshToken.user_id == emp.id))
    control_session.execute(delete(Invitation).where(Invitation.email == emp.email))
    control_session.execute(delete(TenantProvisioningJob).where(TenantProvisioningJob.employee_id == emp.id))
    control_session.execute(delete(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == emp.id))

    if anonymize_audit_metadata:
        emp_email_lower = emp.email.lower()
        audit_rows = control_session.scalars(select(AuditLog)).all()
        for row in audit_rows:
            changed = False
            meta = dict(row.metadata_json or {})
            for key in ("email", "employee_email", "recipient_email"):
                val = meta.get(key)
                if isinstance(val, str) and val.lower() == emp_email_lower:
                    meta[key] = "[DELETED_USER]"
                    changed = True
            if row.target_id == emp_email_lower:
                row.target_id = str(emp.id)
                changed = True
            if row.actor_user_id == emp.id:
                row.actor_user_id = None
                changed = True
            if changed:
                row.metadata_json = meta

    control_session.delete(emp)
    if neon_project_id:
        control_session.add(
            AuditLog(
                actor_user_id=admin_user.id,
                action="employee.neon_project_deletion",
                target_type="user",
                target_id=str(employee_id),
                metadata_json={
                    "neon_project_id": neon_project_id,
                    "status": "pending" if delete_neon_project else "not_requested",
                    "deleted": False,
                },
            )
        )
    control_session.add(
        AuditLog(
            actor_user_id=admin_user.id,
            action="employee.permanently_offboarded",
            target_type="user",
            target_id=str(employee_id),
            metadata_json=sanitize_audit_metadata(
                {
                    "neon_project_deleted": neon_deleted,
                    "neon_project_delete_requested": bool(delete_neon_project),
                    **tenant_counts,
                }
            ),
        )
    )
    control_session.commit()

    # The control-plane deletion is now durable. Neon failure is recorded as a
    # retryable pending task; repeating this endpoint retries it even though the
    # employee account and tenant mapping have already been removed.
    if delete_neon_project and neon_project_id:
        _, neon_deleted = _attempt_neon_project_deletion(
            control_session,
            employee_id=employee_id,
            neon_client=neon_client,
        )

    return DeletionSummary(
        dry_run=False,
        already_deleted=False,
        employee_id=employee_id,
        usage_events=usage_count,
        refresh_tokens=token_count,
        invitations=invite_count,
        tenant_provisioning_jobs=job_count,
        tenant_mappings=mapping_count,
        neon_project_id=neon_project_id,
        neon_project_deleted=neon_deleted,
        **tenant_counts,
    )
