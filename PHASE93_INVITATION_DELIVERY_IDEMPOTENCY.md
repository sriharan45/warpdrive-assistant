# Phase 93 — Invitation Delivery Idempotency Contract

## Problem
The durable outbox provides at-least-once delivery. A process can lose its connection after an external provider accepts a message but before the worker records delivery, causing a retry and potentially a duplicate email.

## Implementation
- Add a stable `idempotency_key` to the provider message contract.
- The dispatcher uses the invitation UUID as the key, so retries of one invitation carry the same key.
- Provider implementations that support idempotency should forward this value using their provider's documented idempotency mechanism.
- The development provider remains local and does not claim external deduplication.

## Validation
- Synthetic SQLite regression checks that a failed first attempt and its retry carry exactly the same key.
- No live email provider, paid service, Production/Preview database, migration, deployment, secret, environment variable, or user data is involved.

## Delivery guarantee
This is an integration contract, not an exactly-once guarantee. Duplicate suppression only applies when a future external provider supports and honors idempotency keys. The outbox remains at-least-once.
