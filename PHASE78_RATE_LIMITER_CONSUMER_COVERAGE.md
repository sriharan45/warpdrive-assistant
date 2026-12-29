# Phase 78 — Rate-Limiter Consumer-Route Regression Coverage

**Scope:** Tests only. Extend the synthetic Phase 52 security suite so each distributed-rate-limiter consumer family is covered when its database provider raises a SQLAlchemy error.

## Coverage added

- Public employee email-check endpoint using `employee_check_rate_limiter`.
- Employee activation endpoint using `login_rate_limiter`.
- Authenticated employee-memory listing endpoint using `memory_rate_limiter`.

Each endpoint is exercised with an injected synthetic provider that raises `SQLAlchemyError`. The tests assert HTTP 503, the `service_unavailable` error code, `Cache-Control: no-store`, and that internal database exception text is absent from the response.

The test first authenticates a synthetic employee against the existing in-memory SQLite fixture. The memory endpoint's configured limiter fails before tenant-memory operations are reached; no tenant data is written.

## Validation

- Run the focused Phase 52 security suite and complete protected quality gate.
- Run the employee-memory workflow, CodeQL (Python and JavaScript/TypeScript), npm audit, pip-audit and Bandit.
- Run all checks on the pull request and again after merge.

## Guardrails

- No runtime code or production behavior is changed.
- No Production requests, accounts, documents, messages, database rows, or schema are touched.
- No secrets, connection strings, environment variables, hosting settings or paid services are changed.
- Production `MEMORY_ENABLED=false` remains unchanged.
- All test data is synthetic and stored in the existing isolated SQLite fixture.
- Strict ₹0 recurring-cost constraint remains in force.
