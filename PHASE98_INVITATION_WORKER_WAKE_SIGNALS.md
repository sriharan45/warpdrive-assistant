# Phase 98 — Reliable Invitation Worker Wake Signals

## Problem
The dispatcher used a shared Event that was cleared around each polling cycle. Event-based clear/wait boundaries are vulnerable to timing races and make it harder to reason about whether a notification arriving during a batch is still pending.

## Implementation
- Replace the wake Event with a Condition and monotonically increasing wake generation.
- The worker records the generation it has observed and waits until it changes, the stop signal arrives, or the bounded poll timeout expires.
- Multiple notifications may coalesce into one subsequent batch, while a notification arriving during an active batch remains pending for the next loop.
- Preserve immediate initial polling, periodic fallback polling, and bounded shutdown.

## Validation
- Synthetic regression blocks the first tick, signals a wake while the tick is active, releases it, and verifies a second tick starts promptly rather than waiting for the polling interval.
- Existing concurrent-start and shutdown-timeout lifecycle regressions remain in the suite.
- No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data is involved.
