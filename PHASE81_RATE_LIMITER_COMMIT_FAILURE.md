# Phase 81 — Rate-Limiter Transaction Commit Failure Regression

**Scope:** Tests only. Extend the synthetic security suite to verify that SQLAlchemy errors raised during transaction commit fail closed and roll back uncommitted rate-limit writes.

## Gap addressed

The distributed limiter already maps SQLAlchemy errors during factory lookup, Session acquisition, SQL execution, rollback cleanup, and Session close to a sanitized unavailable response. Transaction commit is another distinct database operation and now receives explicit endpoint-level regression coverage.

## Regression coverage

- Use the existing isolated SQLite fixture and a wrapper Session.
- Let normal limiter query/insert operations run, then make `commit()` raise a synthetic `SQLAlchemyError`.
- Delegate rollback and close to the underlying SQLite Session while recording each call.
- Exercise authenticated chat and login limiter consumers.
- Assert HTTP 503, `service_unavailable`, `Cache-Control: no-store`, and no exposure of the underlying database error.
- Assert commit, rollback, and close are each invoked for both endpoint paths.
- Verify the failed chat limiter transaction does not persist its rate-limit event.

## Validation

- Run the focused Phase 52 security suite and the complete protected product quality gate.
- Run employee-memory workflows, Python and JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit.
- Require all configured checks to pass on the pull request and again after merge.

## Guardrails

- No runtime application code or normal request behavior is changed.
- All test data is synthetic and remains inside the existing SQLite fixture.
- No Production requests, accounts, documents, messages, tenant records, or database schemas are touched.
- No secrets, connection strings, environment variables, hosting settings, or billing settings are changed.
- Production `MEMORY_ENABLED=false` remains unchanged.
- No paid service or recurring cost is introduced; strict ₹0 remains.
