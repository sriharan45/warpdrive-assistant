# Phase 89 — Invitation Lifecycle Transaction Fail-Closed Handling

## Change

- Admin invitation creation, revocation, and employee invitation acceptance now use the shared guarded authentication commit boundary.
- SQLAlchemy commit failures attempt rollback and return a sanitized HTTP 503 instead of leaking database errors or surfacing an unhandled 500.
- Invitation acceptance only wakes the tenant-provisioning dispatcher after a successful commit, so failed acceptance does not signal work for an uncommitted employee.

## Scope and caveats

- Invitation delivery remains on its existing provider flow; this phase does not redesign delivery/outbox semantics.
- No Production or Preview database access, migrations, deployments, secrets, environment variables, or user data changes.
- Production MEMORY_ENABLED=false and strict ₹0 recurring spend remain unchanged.

## Validation

- Run the full auth, invitation, tenant-provisioning, and reliability regression suites plus all required GitHub quality/security workflows.
