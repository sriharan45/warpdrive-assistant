# Phase 99 — Invitation Outbox Encryption Configuration Safety

## Problem
If the invitation delivery worker starts without an encryption key, encrypted invitation tokens cannot be decrypted. Treating this configuration outage as a delivery attempt would consume retry budget and could permanently fail otherwise valid pending invitations.

## Implementation
- Pause each worker batch immediately when the encryption key is absent or empty.
- Do not query or claim outbox jobs, call the provider, or increment attempt counts in this state.
- Emit a sanitized configuration error without exposing key material or recipient data.
- Resume normal bounded processing after the key is configured; no migration or data rewrite is required.

## Validation
- Synthetic regression verifies a pending job remains pending, has no lease, consumes no attempt, and causes no provider call when the key is missing.
- Existing invitation outbox, retry, lease, worker lifecycle, and security suites remain required CI gates.

## Safety
Code and synthetic-test change only. No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data changes. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.
