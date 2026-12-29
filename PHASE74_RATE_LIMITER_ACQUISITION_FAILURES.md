# Phase 74 — Rate-Limiter Session Acquisition Fail-Closed Handling

**Scope:** Harden the existing distributed rate limiter against SQLAlchemy failures raised before a database session is successfully created. Application behaviour is unchanged for healthy database connections.

## Problem identified

Phase 72 verified database errors during an active limiter transaction. A further inspection found two earlier failure points outside that handler:
- the session-factory provider could raise a `SQLAlchemyError` before returning a factory;
- the returned session factory could raise during connection-pool checkout before a `Session` object existed.

Those paths could escape as an unhandled HTTP 500 rather than the intended fail-closed HTTP 503.

## Changes

- Wrap SQLAlchemy failures from the factory provider as `RateLimitUnavailableError`.
- Move session creation inside the guarded database-operation block.
- Roll back only when a session was successfully created; keep cleanup conditional on session existence.
- Log only exception class names, not database messages or connection details.
- Add endpoint-level regressions for both chat provider failure and login session-creation failure.
- Assert HTTP 503, `Cache-Control: no-store`, `service_unavailable`, and no internal DB exception text in responses.

## Validation

- Run the consolidated Phase 52 security/auth/tenant/memory suite and full protected quality gate.
- Run Python and JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit.
- All tests use the existing synthetic SQLite test harness.

## Guardrails

- No Production login or chat requests are issued by the tests.
- No Production database, data, schema, secrets, environment variables, or hosting settings are modified.
- Production `MEMORY_ENABLED=false` remains unchanged.
- Strict ₹0 recurring-cost constraint remains in force.
