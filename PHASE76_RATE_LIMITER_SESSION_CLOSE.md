# Phase 76 — Rate-Limiter Session Cleanup Failure Handling

**Scope:** Harden the distributed rate limiter when a SQLAlchemy error occurs while closing/releasing the database Session. No normal-path behaviour changes.

## Problem identified

Phases 72 and 74 cover SQLAlchemy failures during queries, provider lookup, and session creation. Inspection found that a SQLAlchemy error raised by `session.close()` in the `finally` block could still escape the rate-limiter's fail-closed exception mapping.

## Changes

- Catch SQLAlchemy failures during session close/release.
- Log only the exception class name.
- Raise the existing sanitized `RateLimitUnavailableError`, allowing API handlers to return HTTP 503/no-store.
- Add synthetic chat and login endpoint tests using a wrapper session that closes its underlying SQLite session and then raises a simulated SQLAlchemy cleanup error.
- Assert both routes return 503, `service_unavailable`, `Cache-Control: no-store`, and do not reveal the driver error text.

## Validation

- Run the targeted Phase 52 suite, the complete protected quality gate, and the employee-memory workflow.
- Run both CodeQL analyses, npm audit, pip-audit and Bandit.
- Test sessions use only the existing synthetic SQLite fixture.

## Guardrails

- No Production requests, login attempts, data, schema, secrets, environment variables, or hosting settings are changed.
- Production `MEMORY_ENABLED=false` remains unchanged.
- No paid service or recurring cost is introduced; strict ₹0 remains.
