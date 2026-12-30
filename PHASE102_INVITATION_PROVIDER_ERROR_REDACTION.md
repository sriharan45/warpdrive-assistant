# Phase 102 — Invitation provider error redaction

## Problem
Delivery providers can include recipient, token, request, or other sensitive payload details in exception messages. Those details must not be persisted in the invitation outbox or written to application logs.

## Implementation
- Add an isolated SQLite regression with a synthetic provider exception containing a unique sensitive marker.
- Verify the dispatcher persists only the exception class name in `last_error`.
- Verify the warning log contains the exception class but not the provider exception message or sensitive marker.
- Preserve retry scheduling and encrypted token retention for a retryable failure; do not discard a valid token before the retry ceiling.

## Validation
- The regression is added to the existing invitation delivery test module and will run through the repository's GitHub Actions quality gate.
- No production provider, live email, or real invitation is used.

## Safety
Test-only change using synthetic data and isolated SQLite fixtures. No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data changes. Production memory settings remain unchanged and strict ₹0 recurring spend is preserved.
