"""Phase 117 regression: dry-run tenant deletion never applies migrations."""

from __future__ import annotations

import unittest
import uuid
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.config import BackendSettings
from backend.deletion_service import _apply_tenant_step
from backend.models import Base, EmployeeTenantDatabase
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION


class TestDryRunNoTenantMigrations(unittest.TestCase):
    def test_dry_run_checks_schema_without_applying_migrations(self) -> None:
        control_engine = create_engine("sqlite:///:memory:")
        tenant_engine = create_engine("sqlite:///:memory:")
        try:
            Base.metadata.create_all(control_engine)
            employee_id = uuid.uuid4()
            with Session(control_engine) as session:
                session.add(
                    EmployeeTenantDatabase(
                        employee_id=employee_id,
                        neon_project_id="synthetic-phase117-project",
                        encrypted_connection_uri="synthetic-encrypted-uri",
                        schema_version=LATEST_TENANT_SCHEMA_VERSION,
                        provisioning_status="ready",
                    )
                )
                session.commit()

                with (
                    patch("backend.deletion_service.decrypt_tenant_uri", return_value="sqlite:///synthetic"),
                    patch("backend.deletion_service.create_db_engine", return_value=tenant_engine),
                    patch("backend.deletion_service.get_tenant_schema_version", return_value=LATEST_TENANT_SCHEMA_VERSION),
                    patch("backend.deletion_service.apply_tenant_migrations") as migrate,
                    patch(
                        "backend.deletion_service.create_session_factory",
                        return_value=lambda: Session(tenant_engine),
                    ),
                ):
                    # Empty current-schema tenant tables are sufficient to exercise the read-only path.
                    from backend.tenant_models import TenantBase
                    TenantBase.metadata.create_all(tenant_engine)
                    counts, project_id = _apply_tenant_step(
                        session,
                        employee_id=employee_id,
                        settings=MagicMock(spec=BackendSettings),
                        tenant_manager=None,
                        dry_run=True,
                    )
                    self.assertEqual(counts["conversations"], 0)
                    self.assertEqual(project_id, "synthetic-phase117-project")
                    migrate.assert_not_called()
        finally:
            tenant_engine.dispose()
            control_engine.dispose()

    def test_dry_run_refuses_outdated_schema_without_migrating(self) -> None:
        control_engine = create_engine("sqlite:///:memory:")
        tenant_engine = create_engine("sqlite:///:memory:")
        try:
            Base.metadata.create_all(control_engine)
            employee_id = uuid.uuid4()
            with Session(control_engine) as session:
                session.add(
                    EmployeeTenantDatabase(
                        employee_id=employee_id,
                        neon_project_id="synthetic-phase117-project",
                        encrypted_connection_uri="synthetic-encrypted-uri",
                        schema_version="old",
                        provisioning_status="ready",
                    )
                )
                session.commit()
                with (
                    patch("backend.deletion_service.decrypt_tenant_uri", return_value="sqlite:///synthetic"),
                    patch("backend.deletion_service.create_db_engine", return_value=tenant_engine),
                    patch("backend.deletion_service.get_tenant_schema_version", return_value="old"),
                    patch("backend.deletion_service.apply_tenant_migrations") as migrate,
                ):
                    from backend.deletion_service import TenantDataPurgeUnavailableError
                    with self.assertRaises(TenantDataPurgeUnavailableError):
                        _apply_tenant_step(
                            session,
                            employee_id=employee_id,
                            settings=MagicMock(spec=BackendSettings),
                            tenant_manager=None,
                            dry_run=True,
                        )
                    migrate.assert_not_called()
        finally:
            tenant_engine.dispose()
            control_engine.dispose()


if __name__ == "__main__":
    unittest.main()
