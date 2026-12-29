# Phase 85 — Rate-Limiter Log Redaction Regression

**Scope:** Test-only. Ensure database and rollback exception details are not written to the rate-limiter application log.

## Security concern

Rate-limiter failures can contain driver messages, hostnames, database URLs, usernames, or credential-like values. API responses are already sanitized; this test pins the corresponding log-sanitization contract so future error handling does not accidentally log `str(exc)`.

## Regression

- Use the existing synthetic Phase 52 SQLite fixture.
- Inject a login-limiter Session whose query raises SQLAlchemyError with a fake connection string.
- Make rollback raise a second SQLAlchemyError with a fake credential token; close delegates to the real SQLite Session.
- Submit a failed login attempt for the synthetic Alice user and assert sanitized HTTP 503, `service_unavailable`, and `Cache-Control: no-store`.
- Capture the `tinylm.security` logger and assert the expected warnings contain only exception class names, not the synthetic DSN or rollback token.
- Verify rollback and Session close are attempted.

## Validation

- Run the focused Phase 52 security suite and protected production quality gate.
- Run Python/JavaScript CodeQL, npm audit, pip-audit and Bandit on the PR and post-merge master.

## Guardrails

- No runtime application behavior or source code is modified.
- Synthetic SQLite fixtures and fake sentinel strings only.
- No Production requests, accounts, credentials, data, schema, secrets, environment variables, Preview resources or hosting settings are touched.
- Production `MEMORY_ENABLED=false` remains unchanged.
- Strict ₹0 recurring costs preserved.
