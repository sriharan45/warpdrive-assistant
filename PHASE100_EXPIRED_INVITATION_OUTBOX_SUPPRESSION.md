# Phase 100 — Expired Invitation Outbox Suppression

## Problem
The invitation dispatcher must not send links for invitations whose validity window has elapsed. This is a security and lifecycle boundary distinct from transient provider delivery failures.

## Implementation
- Add a synthetic SQLite regression that advances an invitation's expiry into the past before the dispatcher processes its pending outbox job.
- Verify the provider is never called, the job is marked inactive, encrypted token material is cleared, and no retry/lease is scheduled.

## Validation
- Existing revoked-invitation, retry, encryption, lease recovery, worker lifecycle, and missing-key regressions remain in the required CI suites.

## Safety
Test-only change. No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data changes. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.
