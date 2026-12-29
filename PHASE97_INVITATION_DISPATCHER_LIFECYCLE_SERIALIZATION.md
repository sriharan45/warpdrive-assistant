# Phase 97 — Invitation Dispatcher Lifecycle Serialization

## Problem
Phase 96 prevents restart after a timed-out stop, but concurrent callers of `start()` could still race: both could observe no live worker before either thread was installed, creating duplicate dispatcher loops.

## Implementation
- Add a dedicated lifecycle lock around worker creation and bounded shutdown.
- Serialize start/stop transitions and check worker liveness while holding the lock.
- Preserve Phase 96 behavior: a timed-out stop retains the live thread reference, and a subsequent start cannot create another worker.

## Validation
- Synthetic concurrency regression releases six simultaneous start callers and verifies exactly one dispatcher loop is created.
- Existing shutdown-timeout regression continues to verify that a live worker remains tracked until it exits.
- No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data is involved.
