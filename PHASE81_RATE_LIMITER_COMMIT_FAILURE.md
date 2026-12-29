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


## Merge, post-merge CI and deployment evidence — 2026-12-29

- PR #78 merged into protected `master` as `ebd48b018305c80f3c0e969ed53eea116f70b988`.
- All five configured master checks passed: product quality gate, Python CodeQL, JavaScript/TypeScript CodeQL, npm audit, and Python audit/Bandit. Workflow runs: `52463118124`, `52463118194`, and `52463118149`.
- Render Production deployment `dep-dcpl0ubbc2fs73a031qg` reached **Live** on Phase 81 master. The replacement process logged application startup complete, Uvicorn running, and `/health/live` HTTP 200.
- Phase 81 changed only the synthetic test suite and Markdown documentation. No runtime code, Production data/schema, secrets, environment variables, hosting settings or paid services changed.
