"""Idempotent CLI to bootstrap/reconcile dedicated tenant Neon DBs for active accounts (Phase 34)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json

from backend.config import load_backend_settings
from backend.database import create_db_engine, create_session_factory, session_scope
from backend.neon_client import NeonManagementClient
from backend.tenant_provisioning_service import TenantProvisioningService


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently bootstrap or reconcile per-employee Neon tenant databases."
    )
    parser.add_argument(
        "--include-admins",
        action="store_true",
        help="Also provision dedicated tenant databases for active admin/test accounts.",
    )
    parser.add_argument(
        "--email",
        action="append",
        dest="emails",
        default=None,
        help="Restrict bootstrap to specific account email(s) (repeatable).",
    )
    parser.add_argument(
        "--reconcile-only",
        action="store_true",
        help="Only retry/reconcile due outbox jobs instead of scanning all active users.",
    )
    parser.add_argument(
        "--force-retry",
        action="store_true",
        help="With --reconcile-only, ignore backoff next_retry_at and retry failed jobs now.",
    )
    args = parser.parse_args(argv)

    settings = load_backend_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL must be configured.")
    if not settings.neon_api_key:
        raise RuntimeError("NEON_API_KEY must be configured to provision tenant Neon projects.")
    if not settings.tenant_secret_encryption_key:
        raise RuntimeError("TENANT_SECRET_ENCRYPTION_KEY must be configured.")

    neon_client = NeonManagementClient(
        api_key=settings.neon_api_key,
        base_url=settings.neon_api_base_url,
        org_id=settings.neon_org_id,
        region_id=settings.neon_region_id,
        pg_version=settings.neon_pg_version,
        timeout_seconds=settings.neon_timeout_seconds,
    )
    svc = TenantProvisioningService(
        neon_client=neon_client,
        encryption_key=settings.tenant_secret_encryption_key,
    )

    engine = create_db_engine(settings.database_url)
    try:
        factory = create_session_factory(engine)
        with session_scope(factory) as session:
            if args.reconcile_only:
                summary = svc.reconcile_due_jobs(session, force=bool(args.force_retry))
            else:
                roles = ("employee", "admin") if args.include_admins else ("employee",)
                summary = svc.bootstrap_active_accounts(session, roles=roles, emails=args.emails)
        print(json.dumps(summary))
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
