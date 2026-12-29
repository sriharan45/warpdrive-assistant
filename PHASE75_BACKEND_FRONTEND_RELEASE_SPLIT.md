# Phase 75 — Backend and Frontend Release Split

**Verification date:** 2026-12-29  
**Scope:** Documentation-only correction after Phase 74 introduced a backend runtime change. No runtime, database, secret, identity, or hosting configuration is modified.

## Verified release state

- Phase 74 PR #71 merged as `3e183dff69fa4e210f4c6cb03ac3874f8ac7020e`.
- Phase 74 is the latest backend application-code release. It handles SQLAlchemy failures while obtaining the rate-limiter provider or creating a Session, converting them to the safe unavailable response. Endpoint regressions cover chat and login and assert 503/no-store/sanitized error behavior.
- PR and post-merge master checks passed: product quality gate, employee-memory suite, Python and JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit.
- Render Production deployment `dep-dcpkc5q9lscs73eg4u8g` is **Live** on backend commit `3e183dff69fa4e210f4c6cb03ac3874f8ac7020e`. The new instance completed startup and Render logs recorded `GET /health/live` HTTP 200.
- Admin and Employee Vercel Production portals remain on their separately verified Phase 68 frontend build SHA `360830d82df3575d95d45cb3bb75bc8e50494b9d`. Phase 74 made no frontend source changes.

## Documentation corrections

- README now distinguishes the latest backend code commit (`3e183df`) from the still-current Vercel frontend code commit (`360830d`).
- Project Knowledge Base now records Phase 74 as the latest backend release and keeps the two Vercel deployment SHAs separate.
- Phase 73 report now contains a superseding note so its earlier “no application-code change after Phase 68” statement is not mistaken for current state.

## Guardrails

- Production `MEMORY_ENABLED=false` remains unchanged.
- No Production DB/schema/users/documents/messages were changed.
- No secrets, Render environment values, Vercel settings, or paid services were changed.
- Render Free, Vercel Hobby and Neon Free remain in place; strict ₹0 recurring cost.
- Preview DB target, Employee-owned Production pilot, optional live cross-tenant probe, expiry cleanup after 2027-01-20 19:11:40 IST, and deferred encrypted database dumps remain as documented.


## Superseding release note — Phase 76 (2026-12-29)

This report's Phase 74 backend release statement records the state at the Phase 75 verification point. It is superseded as the current backend release by Phase 76 PR #73, merged as `945237e2209032512b9b6509b9fbc0005f7b3794`. Phase 76 additionally handles SQLAlchemy exceptions during rate-limiter Session close/release. Render Production deployment `dep-dcpkjv7b9u1s738jolr0` is Live on `945237e`; post-merge quality gate, CodeQL, npm audit, pip-audit and Bandit passed. The Admin and Employee frontend Production builds remain on Phase 68 SHA `360830d` because Phase 76 changed no frontend source.
