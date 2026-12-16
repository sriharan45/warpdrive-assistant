"""Durable outbox provisioning, reconciliation, and lifecycle sync for per-employee Neon DBs (Phase 34)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
import logging
from typing import Protocol
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import AuditLog, EmployeeTenantDatabase, TenantProvisioningJob, User, utcnow
from backend.neon_client import NeonProjectProvisionResult
from backend.security import ensure_utc
from backend.tenant_crypto import decrypt_tenant_uri, encrypt_tenant_uri, redact_connection_uris
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION, apply_tenant_migrations

logger = logging.getLogger("tinylm.backend")


class ProvisioningBackend(Protocol):
    """Protocol for Neon Management API client or mocked test provisioning backend."""

    def ensure_employee_project(
        self,
        *,
        employee_id: str | uuid.UUID,
        existing_project_id: str | None = None,
    ) -> NeonProjectProvisionResult: ...


class TenantProvisioningService:
    """Idempotent control-plane outbox processor and lifecycle coordinator for employee databases."""

    def __init__(
        self,
        *,
        neon_client: ProvisioningBackend | None,
        encryption_key: str | None,
        migration_runner: Callable[[str], str] = apply_tenant_migrations,
    ) -> None:
        self._neon_client = neon_client
        self._encryption_key = encryption_key
        self._migration_runner = migration_runner

    def enqueue_for_employee(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        job_type: str = "provision",
        now: datetime | None = None,
    ) -> tuple[EmployeeTenantDatabase, TenantProvisioningJob]:
        """Idempotently register a tenant DB row and durable outbox job in the caller's transaction."""
        emp_uuid = uuid.UUID(str(employee_id).strip())
        now_utc = now or utcnow()

        tenant = session.scalar(
            select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == emp_uuid)
        )
        if tenant is None:
            tenant = EmployeeTenantDatabase(
                employee_id=emp_uuid,
                provisioning_status="pending",
                access_status="active",
                created_at=now_utc,
                updated_at=now_utc,
            )
            session.add(tenant)
            session.flush()

        idempotency_key = f"provision:{emp_uuid}"
        job = session.scalar(
            select(TenantProvisioningJob).where(TenantProvisioningJob.idempotency_key == idempotency_key)
        )
        if job is None:
            job = TenantProvisioningJob(
                employee_id=emp_uuid,
                tenant_db_id=tenant.id,
                idempotency_key=idempotency_key,
                job_type=job_type,
                status="pending",
                attempts=0,
                created_at=now_utc,
                updated_at=now_utc,
            )
            session.add(job)
            session.flush()

        return tenant, job

    def provision_employee(
        self,
        control_session: Session,
        *,
        employee_id: str | uuid.UUID,
        now: datetime | None = None,
    ) -> EmployeeTenantDatabase:
        """Execute idempotent Neon project creation, URI encryption, and tenant schema migrations."""
        emp_uuid = uuid.UUID(str(employee_id).strip())
        now_utc = now or utcnow()

        user = control_session.scalar(select(User).where(User.id == emp_uuid))
        if user is None:
            raise ValueError(f"Employee {emp_uuid} not found.")

        tenant, job = self.enqueue_for_employee(control_session, employee_id=emp_uuid, now=now_utc)

        if not user.is_active:
            tenant.access_status = "suspended"
            if tenant.suspended_at is None:
                tenant.suspended_at = now_utc
            control_session.flush()
            return tenant

        # Fast-path idempotency: already provisioned and schema current.
        if (
            tenant.provisioning_status == "ready"
            and tenant.encrypted_connection_uri
            and tenant.schema_version == LATEST_TENANT_SCHEMA_VERSION
        ):
            decrypt_tenant_uri(
                tenant.encrypted_connection_uri,
                encryption_key=self._encryption_key,
                employee_id=emp_uuid,
            )
            if job.status != "completed":
                job.status = "completed"
                job.completed_at = job.completed_at or now_utc
                job.last_error = None
                control_session.flush()
            return tenant

        job.status = "in_progress"
        job.locked_at = now_utc
        job.attempts = int(job.attempts) + 1
        job.updated_at = now_utc
        if tenant.provisioning_status != "ready":
            tenant.provisioning_status = "provisioning"
        tenant.updated_at = now_utc
        control_session.flush()

        try:
            raw_uri: str | None = None
            if tenant.encrypted_connection_uri and tenant.neon_project_id:
                raw_uri = decrypt_tenant_uri(
                    tenant.encrypted_connection_uri,
                    encryption_key=self._encryption_key,
                    employee_id=emp_uuid,
                )
            else:
                if self._neon_client is None:
                    raise RuntimeError("NEON_API_KEY is not configured for tenant provisioning.")
                provisioned = self._neon_client.ensure_employee_project(
                    employee_id=emp_uuid,
                    existing_project_id=tenant.neon_project_id,
                )
                tenant.neon_project_id = provisioned.project_id
                tenant.neon_branch_id = provisioned.branch_id
                tenant.neon_endpoint_id = provisioned.endpoint_id
                tenant.neon_database_name = provisioned.database_name
                tenant.neon_role_name = provisioned.role_name
                tenant.encrypted_connection_uri = encrypt_tenant_uri(
                    provisioned.connection_uri,
                    encryption_key=self._encryption_key,
                    employee_id=emp_uuid,
                )
                raw_uri = provisioned.connection_uri
                # Flush Neon IDs & encrypted URI before tenant migrations so retries never create duplicates.
                control_session.flush()

            schema_version = self._migration_runner(raw_uri)
            tenant.schema_version = schema_version
            tenant.provisioning_status = "ready"
            tenant.access_status = "active"
            tenant.last_error = None
            if tenant.provisioned_at is None:
                tenant.provisioned_at = now_utc
            tenant.updated_at = now_utc

            job.status = "completed"
            job.completed_at = now_utc
            job.next_retry_at = None
            job.last_error = None
            job.updated_at = now_utc

            control_session.add(
                AuditLog(
                    actor_user_id=emp_uuid,
                    action="tenant_db.provisioned",
                    target_type="employee_tenant_database",
                    target_id=str(tenant.id),
                    metadata_json={
                        "employee_id": str(emp_uuid),
                        "neon_project_id": tenant.neon_project_id,
                        "schema_version": schema_version,
                    },
                )
            )
            control_session.flush()
            return tenant
        except Exception as exc:
            sanitized = f"{type(exc).__name__}: {redact_connection_uris(str(exc))}".strip(": ")
            tenant.provisioning_status = "failed"
            tenant.last_error = sanitized[:500]
            tenant.updated_at = now_utc

            backoff_seconds = min(3600, 30 * (2 ** min(int(job.attempts), 6)))
            job.status = "failed"
            job.last_error = sanitized[:500]
            job.next_retry_at = now_utc + timedelta(seconds=backoff_seconds)
            job.updated_at = now_utc
            control_session.flush()
            logger.warning(
                "Tenant database provisioning failed for employee %s (%s)",
                emp_uuid,
                type(exc).__name__,
            )
            return tenant

    def reconcile_due_jobs(
        self,
        control_session: Session,
        *,
        limit: int = 20,
        force: bool = False,
        now: datetime | None = None,
    ) -> dict[str, int]:
        """Process pending/retryable provisioning jobs idempotently."""
        now_utc = now or utcnow()
        stmt = (
            select(TenantProvisioningJob)
            .where(TenantProvisioningJob.status.in_(("pending", "failed")))
            .order_by(TenantProvisioningJob.created_at.asc())
            .limit(max(1, min(int(limit), 200)))
        )
        jobs = list(control_session.scalars(stmt).all())
        stats = {"checked": 0, "ready": 0, "failed": 0, "skipped": 0}
        for job in jobs:
            if (
                not force
                and job.status == "failed"
                and job.next_retry_at is not None
                and ensure_utc(job.next_retry_at) > ensure_utc(now_utc)
            ):
                stats["skipped"] += 1
                continue
            stats["checked"] += 1
            tenant = self.provision_employee(control_session, employee_id=job.employee_id, now=now_utc)
            if tenant.provisioning_status == "ready":
                stats["ready"] += 1
            else:
                stats["failed"] += 1
        control_session.flush()
        return stats

    @staticmethod
    def suspend_tenant_access(
        control_session: Session,
        *,
        employee_id: str | uuid.UUID,
        now: datetime | None = None,
    ) -> EmployeeTenantDatabase | None:
        """Block tenant DB access on employee suspension without deleting the Neon project or data."""
        emp_uuid = uuid.UUID(str(employee_id).strip())
        now_utc = now or utcnow()
        tenant = control_session.scalar(
            select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == emp_uuid)
        )
        if tenant is None:
            return None
        tenant.access_status = "suspended"
        tenant.suspended_at = now_utc
        tenant.updated_at = now_utc
        control_session.flush()
        return tenant

    @staticmethod
    def reactivate_tenant_access(
        control_session: Session,
        *,
        employee_id: str | uuid.UUID,
        now: datetime | None = None,
    ) -> EmployeeTenantDatabase | None:
        """Restore tenant DB access when an employee account is reactivated."""
        emp_uuid = uuid.UUID(str(employee_id).strip())
        now_utc = now or utcnow()
        tenant = control_session.scalar(
            select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == emp_uuid)
        )
        if tenant is None:
            return None
        tenant.access_status = "active"
        tenant.suspended_at = None
        tenant.updated_at = now_utc
        control_session.flush()
        return tenant

    def bootstrap_active_accounts(
        self,
        control_session: Session,
        *,
        roles: Sequence[str] = ("employee",),
        emails: Sequence[str] | None = None,
    ) -> dict[str, int]:
        """Idempotently provision dedicated databases for existing active accounts (employees/test admins)."""
        role_set = tuple({str(r).strip().lower() for r in roles if str(r).strip()}) or ("employee",)
        stmt = select(User).where(User.is_active.is_(True), User.role.in_(role_set))
        if emails:
            normalized_emails = [str(e).strip().lower() for e in emails if str(e).strip()]
            stmt = stmt.where(User.email.in_(normalized_emails))
        users = list(control_session.scalars(stmt.order_by(User.created_at.asc())).all())

        summary = {"total": len(users), "ready": 0, "failed": 0}
        for usr in users:
            tenant = self.provision_employee(control_session, employee_id=usr.id)
            if tenant.provisioning_status == "ready":
                summary["ready"] += 1
            else:
                summary["failed"] += 1
        control_session.flush()
        return summary
