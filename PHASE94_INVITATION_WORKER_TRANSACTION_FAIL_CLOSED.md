# Phase 94 — Invitation Worker Transaction Fail-Closed Handling

## Problem
Worker state commits can fail during claim, inactive-invitation cleanup, retry recording, or delivery completion. An unhandled SQLAlchemy failure can abort the current worker batch and leave ambiguous state handling.

## Implementation
- Centralize worker commits in a guarded helper that catches SQLAlchemyError, attempts rollback, suppresses rollback failure, and logs only the exception class.
- A failed claim commit returns false, so no provider call occurs for an uncommitted claim.
- A failed delivery outcome commit returns false and leaves the durable state recoverable by the existing lease mechanism; it never reports delivery success without a committed state transition.
- The stable invitation idempotency key remains available for provider-side deduplication when supported.

## Validation
- Synthetic SQLite regression injects a commit failure during claim and verifies rollback leaves the job pending with zero attempts and no lease.
- No Production/Preview database, migration, deployment, secrets, environment variables, live email, paid service, or user data is involved.
