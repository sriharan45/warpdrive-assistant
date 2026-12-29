# Phase 91 — Invitation Delivery Worker Session Isolation

## Problem
The Phase 90 dispatcher called the delivery provider while its SQLAlchemy session remained open. A slow or blocked provider could hold a database connection and transaction context for the duration of the network operation. Also, if a worker's lease was recovered while its provider call was still running, the older worker could later write a delivery result over the newer worker's state.

## Implementation
- Load and validate invitation delivery data in a short-lived database session.
- Close the session before decrypting the token and invoking the provider.
- Reopen a fresh session to record success or failure.
- Before writing the result, verify that the job is still in_progress and that both its attempt count and lease timestamp match the worker's original claim.
- If a lease has been recovered, the stale worker does not overwrite the newer worker's job state.

## Validation
- Added a synthetic SQLite regression that simulates lease recovery while a provider call is in progress and verifies the stale worker cannot mark the job delivered.
- Existing Phase 90 encryption, retry, inactive-invitation suppression, and stale-lease ceiling regressions remain in the quality gate.
- CI results are pending; no test success is claimed before GitHub Actions completes.

## Delivery semantics
This remains at-least-once delivery. A provider may accept a message before a worker loses its lease or crashes; provider-side idempotency remains the correct future mitigation for duplicate sends.

## Operational safety
- No Production or Preview database access, migration execution, deployment, secrets, environment variables, or user data changes.
- No paid email provider or live email is introduced.
- Production MEMORY_ENABLED=false and strict ₹0 recurring spend remain unchanged.
