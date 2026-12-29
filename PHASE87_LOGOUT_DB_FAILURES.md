# Phase 87 — Logout Database Failure Handling

**Scope:** Authentication runtime hardening plus synthetic SQLite regression coverage.

## Defect addressed

The logout endpoint previously allowed SQLAlchemy failures during refresh-token lookup, audit persistence, or revocation commit to escape the route. A database outage could therefore return a generic server error, with no explicit authentication-service-unavailable contract.

## Change

- Catch SQLAlchemy failures across token lookup, revocation, audit persistence, and commit.
- Attempt rollback before returning a sanitized HTTP 503 response.
- Do not return a successful logout response or clear the browser refresh cookie unless database work completes successfully.
- Preserve existing CSRF validation and normal invalid/missing-token logout behavior.

## Regression coverage

- Inject SQLAlchemy failures during token lookup and commit using synthetic SQLite wrapper Sessions.
- Assert HTTP 503, `service_unavailable`, `Cache-Control: no-store`, and no database error disclosure.
- Assert no cookie-clearing Set-Cookie header is emitted when revocation cannot be confirmed.
- Verify rollback/session cleanup and confirm the original synthetic token remains active after the failed transaction.

## Guardrails

- Tests use synthetic SQLite fixtures only.
- No Production or Preview database access, migrations, deployments, secrets, environment variables, or user data changes.
- Production `MEMORY_ENABLED=false` remains unchanged.
- Strict ₹0 recurring spend is preserved.

## Validation

Run the focused security-hardening test module and all protected GitHub Actions quality/security workflows. Merge only after all required checks pass.
