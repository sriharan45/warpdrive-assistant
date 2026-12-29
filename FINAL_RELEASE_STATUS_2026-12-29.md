# WarpDrive Assistant — Final Release Status

**Status date:** 2026-12-29  
**Repository:** `sriharan45/warpdrive-assistant`  
**Current master:** `6b2b887a1c340622241a04f90c13c95ecd05d007`

## 1. Deployment truth

### Render Production backend

- Service: `warpdrive-assistant` (`srv-dc8lb9c9v7es739i00lg`).
- Latest deployment: `dep-dcpo5hnb9u1s738oc25g`.
- Deployed commit: `6b2b887a1c340622241a04f90c13c95ecd05d007`.
- Render deployment state: **Live**.
- Replacement instance startup completed; Uvicorn started and `GET /health/live` returned HTTP 200 in the post-deployment checks.
- No invitation dispatcher tick-failure messages were found in the post-deployment log window.
- The latest commit is a frontend test-timeout adjustment only. It does not change backend runtime behaviour.

### Vercel Production frontends

- Admin portal deployment `dpl_FHSDRCMhcBrHgeUtnhvP4YZqCPWT`: **READY** on frontend commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`.
- Employee portal deployment `dpl_H6rfN2AZNrGs2ASuoPJgZZS2qD5S`: **READY** on the same frontend commit.
- The latest backend/test-only commits did not require new Vercel frontend deployments.

### Release source split

- Latest backend runtime application-code release remains Phase 76, commit `945237e2209032512b9b6509b9fbc0005f7b3794`.
- Phases 77–101 primarily add documentation and synthetic regression coverage; they do not replace the Phase 76 runtime backend.
- Latest frontend application release remains Phase 68, commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`.
- Master tip `6b2b887` includes the later tests/docs and the Phase 101 retry-ceiling regression.

## 2. CI and automated verification

The post-merge master checks for `6b2b887` completed successfully:

- Production quality gate.
- Python CodeQL.
- JavaScript/TypeScript CodeQL.
- Python dependency audit and Bandit.
- Frontend npm audit.

The required quality gate includes backend compile and regression suites, invitation outbox tests, frontend tests, and the production frontend build. Automated checks use synthetic fixtures; they do not substitute for human acceptance or an independent penetration test.

## 3. Database and recovery posture

- Production Neon schema is at Alembic revision `20261229_0009`.
- Migration 0008/0009 schema objects were verified after the controlled migration.
- The pre-migration recovery branch `pre-prod-schema-migration-2026-12-29` remains preserved. Do not delete it.
- Production memory remains disabled. Keep `MEMORY_ENABLED=false`, `MEMORY_CLASSIFIER_USE_LLM=false`, and `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=false` until separate privacy and product approvals are recorded.
- Do not expose database URLs, credentials, tokens, recovery codes, or other secret values in logs, Git, or chat.

## 4. Preview service restrictions

- Separate Render Preview service: `srv-dcicvcmgekts73ekei10`.
- Latest Render deployment reported **Live** on commit `6eae4af536d83cfb318c10a14d19fe99567b272f`.
- Its environment-key inventory includes `DATABASE_URL`, `NEON_API_KEY`, and `GEMINI_API_KEY`; values are intentionally hidden.
- The actual Preview `DATABASE_URL` target has not been independently verified. An authorized operator must confirm in the Render Dashboard that it points to the dedicated Preview Neon project/branch before any Preview deploy, migration, tenant provisioning, or live data test.
- Do not treat Render's internal health checks alone as proof that the Preview API is externally reachable.

## 5. Invitation delivery limitation

- The current lifespan wires `DevelopmentInvitationDelivery`, not a transactional SMTP/Resend provider.
- The Admin employee approval endpoint issues a one-time activation code and returns it to the authorized Admin for secure out-of-band sharing. This is the supported current onboarding path.
- The development delivery adapter reports a development delivery result; it must not be described as real email delivery.
- No SMTP/Resend provider configuration is present in the current Render service key-name inventory. Do not add a paid provider or change onboarding behaviour without a deliberate provider, privacy, and cost decision.
- Confirm `EXPOSE_DEV_INVITE_URL=false` in the Production Render Dashboard. The value is masked and cannot be verified from the key-name inventory.

## 6. Human and governance acceptance gates

These are intentionally not automated or bypassed:

1. **Admin MFA:** the real Production Admin owner must complete TOTP enrollment and securely retain recovery codes.
2. **Employee pilot:** an existing employee must perform their own Production sign-in, grounded chat/document interaction, and sign-out. Do not collect credentials or create a Production test account.
3. **Preview target confirmation:** authorized operator confirms the hidden Preview database URL target before Preview activity.
4. **External penetration test:** not yet performed.
5. **Gemini privacy approval:** do not submit real employee/company PII or confidential documents until the organization approves the provider data flow, applicable terms, and retention controls.
6. **Temporary-memory expiry:** the recorded expiry boundary is `2027-01-20T13:41:40Z` (19:11:40 IST). Verify cleanup only after that time, only if the row remains, and only with authorized access.
7. **Direct live Production cross-tenant negative probe:** optional and not performed; requires an explicitly authorized, non-invasive plan.
8. **Portable encrypted database dumps:** deferred by project decision for the synthetic-data learning/demo stage. Revisit before real business data or a major cutover; never store unencrypted dumps.

## 7. Completion decision

The automated build/test baseline and the current Production deployment are healthy. The project is **not yet fully accepted for unrestricted real-company-data use** because the human, privacy, Preview-target, and independent security gates above remain open.

Continue to preserve:
- Synthetic-only automated tests.
- Production memory disabled.
- Strict ₹0 recurring-cost constraint.
- Existing recovery branches and provider snapshots.
- No unapproved Production data, schema, secret, or environment changes.

Do not create additional numbered phases unless a concrete defect or acceptance requirement is identified.
