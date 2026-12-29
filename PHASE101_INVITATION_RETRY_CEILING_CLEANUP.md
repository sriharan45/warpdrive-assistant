# Phase 101 — Invitation Delivery Retry-Ceiling Cleanup

## Problem
When the delivery provider fails on the final permitted attempt, the outbox must not retain encrypted invitation-token material or schedule another retry.

## Implementation
- Add a synthetic SQLite regression with the dispatcher retry ceiling set to one.
- Simulate a provider failure and verify the job is marked failed, the encrypted token is cleared, and retry/lease fields are empty.
- Run the dispatcher again and verify the exhausted job is not claimed or sent again.

## Validation
- Existing invitation success, transient retry, provider-negative, stale-lease, revoked/expired suppression, missing-key, and worker lifecycle regressions remain in the required CI suites.

## Safety
Test-only change using isolated SQLite fixtures. No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data changes. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.
