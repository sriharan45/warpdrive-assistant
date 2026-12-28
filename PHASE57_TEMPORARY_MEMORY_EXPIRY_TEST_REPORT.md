# Phase 57 — Temporary Memory Expiry Boundary & Tenant-Scoped Cleanup

**Status:** Merged into master as PR #50 on 2026-12-28; deterministic expiry-boundary and employee-scoped cleanup tests are included in the protected product-quality gate.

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


## Verified merge and CI

- PR #50 merged as `d40802915c4a3087939c28ebf2af683d9b3104ac`.
- The protected PR-head `production-quality-gate`, Python audit/Bandit, npm audit, and both CodeQL language checks completed successfully.
- `tests/test_phase37_context_memory.py` is part of the required quality-gate workflow. Its explicit UTC boundary tests cover visibility one microsecond before expiry, exclusion at `expires_at`, persistence until explicit cleanup, and employee-scoped deletion that preserves the other employee's expired rows.
- This is deterministic synthetic/in-memory SQLite test coverage. It does not establish that an actual Production temporary-memory row has reached its wall-clock expiry or that a live Production cleanup cycle has executed.

## Existing behavior retained

No change was made to expiry computation, 30-day maximum retention, list filtering, cleanup SQL, tenant resolution, or employee memory rollout. This phase adds deterministic regression coverage only.
