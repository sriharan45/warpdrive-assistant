"""Phase 116 regression: tenant purge must fail closed without connection material."""

from __future__ import annotations

import unittest
import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.deletion_service import TenantDataPurgeUnavailableError, _apply_tenant_step
from backend.models import Base, EmployeeTenantDatabase


class TestTenantPurgeMissingConnection(unittest.TestCase):
    def test_existing_tenant_without_connection_uri_is_not_reported_as_purged(self) -> None:
        engine = create_engine("sqlite:///:memory:")
        try:
            Base.metadata.create_all(engine)
            employee_id = uuid.uuid4()
            with Session(engine) as session:
                session.add(
                    EmployeeTenantDatabase(
                        employee_id=employee_id,
                        neon_project_id="synthetic-phase116-project",
                        encrypted_connection_uri=None,
                        provisioning_status="ready",
                    )
                )
                session.commit()

                with self.assertRaisesRegex(
                    TenantDataPurgeUnavailableError,
                    "data purge was not performed",
                ):
                    _apply_tenant_step(
                        session,
                        employee_id=employee_id,
                        settings=None,  # URI validation must fail before settings are used.
                        tenant_manager=None,
                        dry_run=False,
                    )
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
