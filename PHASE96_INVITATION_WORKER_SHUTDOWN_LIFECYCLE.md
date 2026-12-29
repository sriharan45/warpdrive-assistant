# Phase 96 — Invitation Worker Shutdown Lifecycle

## Problem
A timed-out worker stop unconditionally cleared the thread reference. If a provider call or worker tick was still running, a later start could create a second dispatcher thread while the original worker remained alive.

## Implementation
- Retain the thread reference when the bounded join times out.
- Allow a new worker to start only after the previous thread has actually exited.
- Clear the reference after confirmed thread termination; preserve bounded shutdown behavior.

## Validation
- Synthetic SQLite-backed regression blocks a worker tick, forces a short stop timeout, verifies the live thread remains tracked, and verifies start does not create a duplicate worker.
- The test releases the worker and confirms normal cleanup.
- No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data is involved.
