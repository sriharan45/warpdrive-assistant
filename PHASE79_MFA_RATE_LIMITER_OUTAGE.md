# Phase 79 — Admin MFA Rate-Limiter Outage Regression

**Scope:** Test-only. Cover the Admin MFA verification route's use of the shared distributed login limiter during a database outage.

## Gap addressed

Primary login and employee activation use the distributed login limiter and already have outage regressions. Admin MFA verification uses the same limiter through a distinct route and challenge-token path; this test makes that consumer explicit in the endpoint-level failure coverage.

## Regression

- Create a short-lived MFA challenge token for the synthetic Admin fixture in the existing SQLite test database.
- Inject a provider that raises a simulated SQLAlchemy error into the login limiter.
- Call `POST /api/auth/mfa/verify`.
- Assert sanitized HTTP 503, `service_unavailable`, `Cache-Control: no-store`, and no exposure of the underlying database error text.

The error is expected at the limiter check before the route reads the Admin's MFA enrollment or verifies a code; no MFA secret or recovery code is needed.

## Validation

- Run the focused Phase 52 security suite and complete protected quality gate.
- Run employee-memory tests, Python and JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit.
- Require the same checks after merge.

## Guardrails

- No runtime code is changed.
- Only synthetic SQLite test fixtures and ephemeral signed challenge tokens are used.
- No Production MFA enrollment, challenge, login, user, database data/schema, secret, or environment setting is touched.
- Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.
