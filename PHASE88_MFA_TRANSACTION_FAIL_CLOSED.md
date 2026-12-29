# Phase 88 — Admin MFA Transaction Fail-Closed Handling

## Defect addressed

Admin MFA operations that rotate sessions could stage a new refresh cookie before the database commit completed. A failed commit could leave the browser holding a refresh token that was never durably stored.

## Change

- Added a shared authentication transaction commit boundary that catches SQLAlchemy commit failures, attempts rollback, and raises a sanitized HTTP 503 response.
- Applied the guarded commit boundary to Admin MFA setup, confirmation, recovery-code regeneration, and disable.
- Changed session rotation to return the new raw refresh token to its caller without mutating the response.
- Emit the rotated HttpOnly refresh cookie only after the database commit succeeds.

## Regression coverage

- Added a synthetic failing-session regression covering commit failure and secondary rollback failure.
- Assert sanitized HTTP 503 behavior and that both commit and rollback attempts occur.

## Guardrails

- Synthetic test doubles only; no Production or Preview database access, migrations, deployments, secrets, environment variables, or user data changes.
- Production MEMORY_ENABLED=false remains unchanged.
- Strict ₹0 recurring spend is preserved.

## Validation

Run the focused security-hardening test module and all protected GitHub Actions quality/security workflows. Merge only after all required checks pass.
