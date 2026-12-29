# Phase 84 — Refresh-Token Database Failure Handling

**Scope:** Authentication runtime hardening plus synthetic SQLite regression coverage.

## Defect addressed

The refresh-token endpoint previously allowed SQLAlchemy failures during token lookup, replacement-token flush, or transaction commit to escape the route. A database outage could therefore produce a generic internal-server response rather than a deliberate authentication-service-unavailable response.

## Change

- Catch SQLAlchemy database errors across refresh-token lookup, rotation, audit persistence, and commit.
- Attempt transaction rollback before returning a sanitized HTTP 503 response.
- Do not issue a replacement refresh cookie unless the rotation transaction commits successfully.
- Preserve existing invalid-token, expiry, replay-detection, and CSRF behavior.

## Regression coverage

- Inject synthetic SQLAlchemy errors at refresh-token lookup, replacement-token flush, and commit.
- Assert HTTP 503, service_unavailable, Cache-Control: no-store, and no database error disclosure.
- Assert no replacement Set-Cookie header is issued.
- Verify the original synthetic refresh token remains active and no partial replacement token is persisted.
- Verify rollback and session closure are attempted.

## Guardrails

- Tests use the existing synthetic SQLite fixture only.
- No Production requests, identities, tenant data, documents, messages, schemas, secrets, or environment variables are changed.
- No Preview database access, migration, or deployment is performed.
- Production MEMORY_ENABLED=false remains unchanged.
- Strict ₹0 recurring spend is preserved.

## Validation

Run the focused Phase 52 security suite and the protected GitHub Actions quality/security workflows on the pull request. Merge only after all required checks pass.
