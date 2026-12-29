# Phase 82 — Release and Acceptance Synchronization

**Verification date:** 2026-12-29  
**Scope:** Documentation and acceptance-backlog synchronization only.

## Current release truth

- Protected `master`: `ebd48b018305c80f3c0e969ed53eea116f70b988` (Phase 81).
- Latest Render Production deployment: `dep-dcpl0ubbc2fs73a031qg`, **Live** on Phase 81 master. Application startup completed and `/health/live` returned HTTP 200.
- Latest runtime backend application-code change remains Phase 76 commit `945237e2209032512b9b6509b9fbc0005f7b3794`. Phases 77–81 changed documentation and synthetic regression tests only.
- Latest Vercel Admin/Employee frontend code remains Phase 68 commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`; no frontend redeploy is needed for Phases 77–81.
- Phase 80 PR #77 merged as `c72ecaee754a821439b2520967a06c41627a8195`; rollback failure regressions passed.
- Phase 81 PR #78 merged as `ebd48b018305c80f3c0e969ed53eea116f70b988`; commit failure regressions passed.
- All five post-merge checks on Phase 81 master passed: product quality gate, Python CodeQL, JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit. Master workflow runs: `52463118124`, `52463118194`, `52463118149`.

## Rate-limiter resilience coverage now present

Synthetic regression coverage exercises:
- Primary chat and login rate-limiters during SQLAlchemy query failure.
- Provider lookup, Session acquisition, and Session close failures.
- Employee email check, activation, employee-memory list, and Admin MFA route consumers.
- Rollback failure after the initial query failure.
- Commit failure after the limiter query/insert path, including verification that the failed chat event is not persisted.

These changes leave the application runtime behavior unchanged. No Production requests were made for these tests.

## Acceptance backlog retained

1. **Preview target confirmation:** An authorized operator must confirm in Render Dashboard that the separate Preview service's hidden `DATABASE_URL` points to the dedicated Preview Neon branch/database. Do not deploy, migrate, or provision Preview until verified.
2. **Existing Employee pilot:** An existing employee must perform their own Production sign-in, first grounded chat/document interaction, and sign-out. Credentials must remain private; do not create a Production test account.
3. **Live Production cross-tenant probe:** Remains optional and unperformed pending an authorized, non-invasive test plan.
4. **Temporary-memory expiry cleanup:** Wait until `2027-01-20T13:41:40Z` (2027-01-20 19:11:40 IST); verify only if the row still exists and access is authorized.
5. **Portable encrypted dumps:** Remain deferred by project decision. Never store unencrypted database dumps.

## Guardrails

- Production `MEMORY_ENABLED=false` remains unchanged.
- No Production users, documents, messages, tenant records, database schemas, secrets, or environment values were changed.
- All automated tests use synthetic data.
- Existing Render Free, Vercel Hobby and Neon Free resources only; strict ₹0 recurring-cost constraint preserved.
