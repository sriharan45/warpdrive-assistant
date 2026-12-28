# Phase 57 — Temporary Memory Expiry Boundary & Tenant-Scoped Cleanup

**Status:** Test and required-CI integration implemented on an isolated branch; PR validation pending.

## Coverage added

The Phase 37 in-memory SQLite suite now verifies the temporary-memory retention boundary deterministically using explicit UTC timestamps:

- A task remains visible one microsecond before its stored `expires_at`.
- At exactly `expires_at`, normal reads exclude that task.
- With cleanup-on-read disabled for the test, the row remains physically stored until the cleanup operation is called.
- Cleanup scoped to Employee A deletes A's expired row and leaves Employee B's equally-expired row untouched.
- Employee B's row is removed only when cleanup is explicitly scoped to Employee B.
- A separate not-yet-expired row remains intact throughout.

The existing Phase 42 required product-quality workflow now runs `tests/test_phase37_context_memory.py`, so these retention tests are part of the protected pull-request gate rather than being an unexecuted standalone test.

## Test isolation and privacy

- All new records use synthetic employees and an in-memory SQLite database.
- No Neon, Render Preview database, Production database, real employee account, or external LLM is used by the new test.
- The test does not modify application retention policy or any environment variable.
- `MEMORY_ENABLED=false` and all four privacy flags remain unchanged.

## Existing behavior retained

No change was made to expiry computation, 30-day maximum retention, list filtering, cleanup SQL, tenant resolution, or employee memory rollout. This phase adds deterministic regression coverage only.
