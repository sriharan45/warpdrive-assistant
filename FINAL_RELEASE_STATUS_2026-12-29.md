# WarpDrive Assistant — Final Release Status

**Status date:** 2026-12-29  
**Repository:** `sriharan45/warpdrive-assistant`  
**Audited application-code master baseline:** `4d80c4083278f0730d0d74cec5af4d1deae8ac6d` (PR #111)

## 1. Deployment truth

### Render Production backend

- Service: `warpdrive-assistant` (`srv-dc8lb9c9v7es739i00lg`).
- Service plan: Free; automatic deployment is enabled for commits to `master`.
- Production Preview generation and pull-request previews are disabled on this service.
- Application-code baseline: `4d80c4083278f0730d0d74cec5af4d1deae8ac6d`.
- Historical application-code deployment: `dep-dcps0grbc2fs73aabj3g` for commit `4d80c408`; it was Live after PR #111 and was later superseded by the documentation-only master deployment below.
- Current Render deployment: `dep-dcps3e29lscs73erbqjg` for documentation-only master commit `2f8d08b3432e8c870697f495c2ce8953af0b0015`; Render reports **Live**. The running application code remains the `4d80c408` baseline because PR #112 changed only this release-status document.
- Post-merge Phase 42 quality gate, dependency/static security scans, and Python/JavaScript CodeQL all completed successfully for application commit `4d80c408`. The same three workflows also completed successfully on documentation-only master commit `2f8d08b`.
- No manual deployment was triggered. No Preview deployment, production schema migration, tenant provisioning, or real employee offboarding was executed as part of these changes.

### Vercel Production frontends

- Admin portal deployment `dpl_FHSDRCMhcBrHgeUtnhvP4YZqCPWT`: last recorded **READY** on frontend commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`.
- Employee portal deployment `dpl_H6rfN2AZNrGs2ASuoPJgZZS2qD5S`: last recorded **READY** on the same frontend commit.
- PRs #104, #106, #107, #109, #110 and #111 did not change frontend source; no Vercel frontend deployment was triggered for them.

### Backend security changes merged

- **PR #104** — hid employee memory content and employee UUIDs from default reconciliation object representations; added regression coverage.
- **PR #106** — reconciliation reports now use opaque ordinal source IDs, accept only the supported profile-key allowlist, and reuse the central prompt-injection detector.
- **PR #107** — rejects policy, entitlement, approval and advance-notice claims from personal memory candidates, matching the migration runbook.
- **PR #109** — makes employee offboarding retry-safe across control-plane and tenant deletion stages. Account suspension and token revocation commit first; tenant purge is retryable; control-plane cleanup commits before external Neon project deletion; pending Neon deletion is recorded for safe retry.
- **PR #111** — makes development invitation URL exposure fail closed: the dataclass default and missing JSON-config fallback are now `false`; `.env.example` documents `EXPOSE_DEV_INVITE_URL=false`; explicit opt-in remains test-covered.

The audited application-code baseline is commit `4d80c408` (PR #111). Current master is `2f8d08b` (PR #112), a documentation-only commit; no application source changed in PR #112.

## 2. CI and automated verification

Pre-merge CI passed for PRs #106, #107, #109 and #111:

- Product quality gate.
- Python and JavaScript/TypeScript CodeQL.
- Dependency/static security scans (pip-audit, Bandit and npm audit).
- Employee-memory regression workflow.

The post-merge master workflows for `4d80c408` all completed successfully: Phase 42 product quality gate, Python and JavaScript/TypeScript CodeQL, and dependency/static security scans (pip-audit, Bandit and npm audit).

The quality gate includes backend compilation and regression suites, invitation outbox tests, frontend tests and a production frontend build. Automated synthetic tests do not replace human acceptance or an independent penetration test.

## 3. Database and recovery posture

- Last recorded Production Neon schema revision: `20261229_0009`.
- The follow-up PRs #104, #106, #107, #109 and #111 introduced no schema migrations.
- The pre-migration recovery branch `pre-prod-schema-migration-2026-12-29` remains preserved. Do not delete it.
- Production memory remains disabled. Keep `MEMORY_ENABLED=false`, `MEMORY_CLASSIFIER_USE_LLM=false` and `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=false` until separate privacy and product approvals are recorded.
- No real employee memory migration, Gemini processing of legacy memory, or real employee offboarding was performed.
- No database URLs, credentials, tokens, recovery codes or other secret values may be exposed in logs, Git or chat.

## 4. Preview and cost restrictions

- No Preview deployment is required for the current source-level security work, and none was started.
- The Production Render service reports pull-request Preview generation as disabled.
- The separate Preview environment was not used or independently validated; its database target is therefore not an acceptance result. Before any future Preview use, an authorized operator must verify that its hidden database URL targets a dedicated Preview Neon project/branch.
- Do not add paid services, new hosting, external email providers or scheduled infrastructure without an explicit cost/privacy decision. Preserve the strict ₹0 recurring-cost constraint.

## 5. Invitation delivery limitation

- The current lifespan wires `DevelopmentInvitationDelivery`, not a transactional SMTP/Resend provider.
- The Admin employee approval endpoint issues a one-time activation code and returns it to the authorized Admin for secure out-of-band sharing. This is the supported current onboarding path.
- The development delivery adapter reports a development delivery result; it must not be described as real email delivery.
- Do not add a paid provider or change onboarding behaviour without a deliberate provider, privacy and cost decision.
- Confirm `EXPOSE_DEV_INVITE_URL=false` in the Production Render Dashboard. The value is masked and has not been independently verified in this audit.

## 6. Human and governance acceptance gates

These remain outside automated CI and must not be bypassed:

1. **Admin MFA:** the real Production Admin owner must complete TOTP enrollment and securely retain recovery codes.
2. **Employee pilot:** an existing employee must perform their own Production sign-in, grounded chat/document interaction and sign-out. Do not collect credentials or create a Production test account.
3. **External penetration test:** not yet performed.
4. **Gemini privacy approval:** do not submit real employee/company PII or confidential documents until the organization approves the provider data flow, applicable terms and retention controls.
5. **Temporary-memory expiry:** the recorded expiry boundary is `2027-01-20T13:41:40Z` (19:11:40 IST). Verify cleanup only after that time, only if the row remains, and only with authorized access.
6. **Direct live Production cross-tenant negative probe:** optional and not performed; it requires an explicitly authorized, non-invasive plan.
7. **Portable encrypted database dumps:** deferred by project decision for the synthetic-data learning/demo stage. Revisit before real business data or a major cutover; never store unencrypted dumps.

Preview target confirmation is not a current release gate because Preview is not being used. It becomes a prerequisite only before any future Preview operation.

## 7. Completion decision

The PR-level automated verification and post-merge master workflows for application commit `4d80c408` all completed successfully: Phase 42 product quality gate, Python/JavaScript CodeQL, and dependency/static security scans. The subsequent documentation-only master commit `2f8d08b` also passed all three master workflows and is deployed by Render as `dep-dcps3e29lscs73erbqjg` (**Live**). The Admin and Employee Vercel Production deployments remain **READY** on frontend commit `360830d`. The service remains on the Free plan with automatic master-branch deployment and Preview generation disabled. The project is **not yet accepted for unrestricted real-company-data use** because the human, privacy and independent-security gates above remain open.

Continue to preserve:

- Synthetic-only automated tests.
- Production memory disabled.
- No real employee memory migration or real offboarding during this security audit.
- Strict ₹0 recurring-cost constraint.
- Existing recovery branches and provider snapshots.
- No unapproved Production data, schema, secret or environment changes.

Do not create additional numbered phases unless a concrete defect or acceptance requirement is identified.
