# Phase 62 — SQL-Based Employee Summary Counts

**Status:** Merged and deployed to Render production.  
**PR:** [#56](https://github.com/sriharan45/warpdrive-assistant/pull/56)  
**Merge commit:** `6fa74132ed0a3f58ffc4c146ee85ad88235c5f42`  
**Base:** Phase 61 merge `55e54940ef8283189baef200ab47d5c1ba1de3a7`.

## Problem

The shared Admin Overview/Analytics employee-summary helper previously loaded all employee email addresses and every potentially pending invitation ORM row into Python to derive four summary counts. This unnecessarily transfers personal data into application memory and scales with the raw number of accounts and invitations rather than the small aggregate response.

## Changes

- Replaced separate active/suspended row counts with one grouped SQL count by `users.is_active`.
- Replaced employee email materialization and invitation ORM loading with a SQL `COUNT(DISTINCT LOWER(email))` over eligible invitation rows.
- Used a correlated `NOT EXISTS` against registered employee accounts so case-insensitive email matching is preserved.
- Moved expiry filtering into SQL while preserving all existing exclusions: accepted, revoked, locked, five-or-more failed activation attempts, expired invitations, and already registered employee emails.
- Preserved the helper's four-value return tuple and Admin Overview/Analytics response fields.
- Added a regression test that seeds synthetic employee/invitation states and verifies both count semantics and aggregate SQL query shape.
- Added the new regression as an explicit protected quality-gate step.

## Safety and scope

- No schema or migration changes.
- No production or Preview database data is read or modified by the tests.
- No credentials, deployment settings, privacy flags, or paid infrastructure are changed.
- Only the shared Admin summary helper, its regression test, quality-gate invocation, and this report are changed.

## Validation

The Phase 62 PR quality gate (including the targeted SQL employee-summary regression), dependency/static security scans, Python and JavaScript/TypeScript CodeQL, and employee-memory regression workflow all passed. The corresponding master-push product-quality gate, dependency/static security scans, and both CodeQL analyses also passed. Render deployment `dep-dcp5918m7kps73a7qscg` for merge commit `6fa74132ed0a3f58ffc4c146ee85ad88235c5f42` reached `live` status; the configured service health-check path is `/health/live`. No separate manual HTTP smoke-test result is recorded.
