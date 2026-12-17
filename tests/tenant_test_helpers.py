"""Shared test helper to provision isolated per-user SQLite tenant databases for legacy test fixtures."""

from __future__ import annotations

from pathlib import Path
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.models import EmployeeTenantDatabase, User
from backend.tenant_crypto import encrypt_tenant_uri
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION, apply_tenant_migrations

TEST_TENANT_ENCRYPTION_KEY = "test_suite_tenant_encryption_key_32chars!"


def seed_test_tenant_databases(
    session_factory: sessionmaker[Session],
    base_dir: Path,
    *,
    encryption_key: str = TEST_TENANT_ENCRYPTION_KEY,
) -> dict[uuid.UUID, str]:
    """Provision a physically separate SQLite tenant DB for every User lacking a registry row."""
    tenant_dir = Path(base_dir) / "tenant_dbs"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    uris_by_user: dict[uuid.UUID, str] = {}

    with session_factory() as s:
        users = list(s.scalars(select(User)).all())
        for user in users:
            db_path = (tenant_dir / f"tenant_{user.id.hex}.sqlite").as_posix()
            raw_uri = f"sqlite:///{db_path}"
            uris_by_user[user.id] = raw_uri
            existing = s.scalar(
                select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == user.id)
            )
            if existing is not None:
                continue
            apply_tenant_migrations(raw_uri)
            s.add(
                EmployeeTenantDatabase(
                    employee_id=user.id,
                    neon_project_id=f"test-proj-{user.id.hex[:12]}",
                    neon_branch_id="br-test-main",
                    neon_endpoint_id="ep-test-rw",
                    neon_database_name="neondb",
                    neon_role_name="neondb_owner",
                    encrypted_connection_uri=encrypt_tenant_uri(
                        raw_uri,
                        encryption_key=encryption_key,
                        employee_id=user.id,
                    ),
                    schema_version=LATEST_TENANT_SCHEMA_VERSION,
                    provisioning_status="ready",
                    access_status="active" if user.is_active else "suspended",
                )
            )
        s.commit()
    return uris_by_user
