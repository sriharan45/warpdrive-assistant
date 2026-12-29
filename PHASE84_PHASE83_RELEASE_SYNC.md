# Phase 84 — Phase 83 Release Evidence Synchronization

**Verification date:** 2026-12-29  
**Scope:** Documentation-only release handover refresh.

## Verified Phase 83 release

- PR #80 merged into protected `master` as `5c1c0b2414db061ae86e0d6bcf2aecc2a708cca0`.
- All five required post-merge master checks passed: product quality gate, Python CodeQL, JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit.
- Render Production deployment `dep-dcpl8v49v7es73f2j3ug` reached **Live** on Phase 83 master. The new instance completed startup, Uvicorn ran, and `/health/live` returned HTTP 200.
- Phase 83 adds synthetic coverage for `Session.flush()` failure during failed-login rate-limit recording. The login endpoint returns sanitized 503, rollback is attempted, both limiter Sessions are closed, and the pending event is not persisted.

## Current release revisions

- Render master deployment: Phase 83 SHA `5c1c0b2`.
- Latest runtime backend source: Phase 76 SHA `945237e`; Phases 77–83 contain documentation and synthetic regression tests only.
- Latest Vercel Admin/Employee frontend source: Phase 68 SHA `360830d`; no frontend deploy is required for Phase 83.

## Documentation synchronized

- README now identifies the current Render master deployment and separates it from the unchanged runtime backend and Vercel frontend releases.
- Project Knowledge Base records Phase 83 merge, CI, deployment and current acceptance status.
- Phase 83 report now records its merge, post-merge checks and Render Live evidence.
- GitHub acceptance issues #8 and #11 are scheduled for a matching Phase 83 evidence append after this PR merges.

## Outstanding acceptance items remain open

1. An authorized operator must verify the hidden Preview Render `DATABASE_URL` targets the dedicated Preview Neon DB/branch before any Preview deploy, migration or provisioning.
2. An existing Employee must perform their own Production sign-in, first grounded chat/document interaction and sign-out. No password collection or Production test account.
3. The direct live Production cross-tenant probe remains optional/unperformed pending an authorized, non-invasive plan.
4. Temporary-memory cleanup may only be checked after `2027-01-20T13:41:40Z` (2027-01-20 19:11:40 IST), and only if the row remains and access is authorized.
5. Portable encrypted `pg_dump` remains deferred; never store unencrypted dumps.

## Guardrails

- Production `MEMORY_ENABLED=false` stays unchanged.
- No Production identity, document, chat, tenant data, schema, secret, environment variable or hosting configuration changed.
- Automated tests use synthetic data only.
- Existing free tiers only; strict ₹0 recurring costs preserved.
