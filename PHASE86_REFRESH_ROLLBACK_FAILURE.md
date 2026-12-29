# Phase 86 — Refresh-Token Rollback Failure Regression

**Scope:** Synthetic SQLite regression coverage only; no runtime code changes.

## Failure scenario

Phase 85 handles SQLAlchemy failures during refresh-token lookup, flush, and commit, and attempts rollback before returning a sanitized service-unavailable response. This regression exercises the additional case where the refresh operation fails and the route's first rollback attempt also raises a SQLAlchemy error.

## Expected behavior

- Refresh returns HTTP 503 with `service_unavailable` and `Cache-Control: no-store`.
- Neither the database operation error nor rollback cleanup error is disclosed.
- No replacement refresh cookie is emitted.
- The request-scoped database dependency retries rollback during exception cleanup; the retry and Session close are verified.
- The original synthetic refresh token remains active and no replacement token persists.

## Validation

Run the focused security-hardening test module and all protected GitHub Actions quality/security workflows. Merge only after all required checks pass.

## Guardrails

- Synthetic in-memory SQLite fixture only.
- No Production or Preview database access, migrations, deployments, secrets, environment variables, or user data changes.
- Production `MEMORY_ENABLED=false` remains unchanged.
- Strict ₹0 recurring spend is preserved.
