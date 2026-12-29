# Phase 90 — Encrypted Invitation Delivery Outbox

## Problem
Invitation delivery previously ran before the invitation database transaction committed. A provider could accept an email and the later database commit could fail, leaving the recipient with a link that did not exist.

## Implementation
- Persist the invitation and one unique delivery-outbox row in the same transaction.
- Encrypt the raw single-use token with AES-GCM and invitation-scoped associated data. The invitation table continues to store only the token hash.
- Process pending delivery jobs with a bounded background dispatcher, atomic claims, stale-lease recovery, exponential retry delay, and a five-attempt ceiling.
- Re-check invitation state and expiry immediately before delivery; revoked, accepted, or expired invitations are not sent.
- Clear encrypted token material after successful delivery or invalidation. Logs contain exception class names only, never invitation tokens, URLs, or recipient addresses.
- The development provider remains local and no paid email service is introduced.

## Validation
- Synthetic SQLite/Alembic tests cover encryption and invitation binding, successful delivery, token clearing, transient failure and retry, explicit negative provider results, and revoked invitation suppression.
- Existing migration schema assertions include the new outbox table.

## Operational safety
- Migration is code-only and has not been applied to Production or Preview.
- No live email is sent by tests; no Production/Preview database, secrets, environment variables, or deployments are modified.
- Production MEMORY_ENABLED=false and the strict ₹0 recurring-cost guardrail remain unchanged.
