# Phase 95 — Invitation Outbox Per-Job Failure Isolation

## Problem
A SQLAlchemy failure while claiming or processing one outbox candidate could escape run_once() and abort the remaining jobs in the current bounded batch.

## Implementation
- Catch SQLAlchemyError around each candidate's claim/delivery lifecycle.
- Log only the exception class and count the affected candidate as failed; continue processing later candidates.
- Keep candidate session scopes isolated and retain existing lease recovery and provider idempotency-key behavior.

## Validation
- Synthetic SQLite regression adds two pending invitations, injects a database error for the first claim, and verifies the second job is still delivered in the same batch.
- No Production/Preview database, migration, deployment, secrets, environment variables, live email, paid service, or user data is involved.
