# Phase 36 — Security & Admin Audit Hardening Report

**Date:** 2026-12-17  
**Repository:** `C:\WarpDriveAssistant\warpdrive-assistant` (`sriharan45/warpdrive-assistant`)  
**Fix Branch:** `fix/phase34-security-admin-audit` (branched from `feature/phase34-intelligent-employee-memory` at `9c016cb`)  
**Base Phase 34 Branch:** `feature/phase34-intelligent-employee-memory` (untouched at `9c016cb`)  
**PR #2 Status:** Untouched (open, unmerged; no changes pushed or merged)

---

## 1. Independent Verification of Findings

Both review findings were **100% reproducible** in the Phase 34 branch (`9c016cb`):

### Finding 1 — Neon Management API Transport Security (Reproducible)
- **`backend/config.py` (lines 420–422):** `BackendSettings.validate()` explicitly allowed both `https://` and `http://` for `neon_api_base_url` (`NEON_API_BASE_URL`).
- **`backend/neon_client.py` (`NeonManagementClient.__init__`):** Accepted any `base_url` string without validating scheme or host, allowing `Authorization: Bearer <NEON_API_KEY>` to be sent over plaintext `http://`.

### Finding 2 — Admin Audit Reliability (Reproducible)
- **`backend/admin_chat_routes.py`:**
  - `admin_list_conversations` and `admin_list_feedback` caught `except Exception: session.rollback(); continue` on per-tenant DB errors and returned `items=[], total=0` when `tenant_client_manager is None`, silently presenting incomplete multi-employee audit responses as `200 OK` complete results.
  - `admin_get_conversation` caught `except Exception: session.rollback(); continue` and subsequently raised `HTTP 404 Conversation not found` even when the target tenant database was unreachable or decryption failed (`503` condition masked as `404`).
  - `admin_list_conversations` and `admin_list_feedback` applied `.limit(limit + offset)` per tenant DB **before** computing `total = len(collected)`, causing `total` to be truncated to `<= (limit + offset) * num_tenants` instead of representing the true count across the requested employee scope.
  - SQL tie-breaking used `id.asc()` while Python global sorting used `str(item.id)` with `reverse=True` (`id.desc()`), and Python sorting did not normalize naive/aware timestamps with `ensure_utc()`.

---

## 2. Exact Files Changed & Fixes Applied

1. **[`backend/neon_client.py`](../backend/neon_client.py)**
   - Added `validate_neon_api_base_url(base_url: str) -> str`: enforces `https` scheme, valid hostname, and no embedded URL credentials (`username`/`password`), raising `ValueError` otherwise.
   - Applied `validate_neon_api_base_url(base_url)` in `NeonManagementClient.__init__()` before any HTTP client or request is constructed. Preserved `transport: httpx.BaseTransport | None = None` so `httpx.MockTransport` works cleanly with `https://...` URLs.

2. **[`backend/config.py`](../backend/config.py)**
   - Replaced the `http://`-permitting check in `BackendSettings.validate()` with `validate_neon_api_base_url(self.neon_api_base_url)`.
   - Changed `BackendSettings.tenant_provisioning_dispatcher_enabled` default and `load_backend_settings()` unset fallback from `True` to `False` (requiring explicit `TENANT_PROVISIONING_DISPATCHER_ENABLED=true` opt-in).

3. **[`backend/chat_schemas.py`](../backend/chat_schemas.py)**
   - Added `AdminTenantAuditFailure` (`employee_id`, `employee_email`, `error_type`).
   - Added backward-compatible defaulted fields to `AdminConversationListResponse` and `AdminFeedbackListResponse`:
     - `partial: bool = False`
     - `tenant_total: int = 0`
     - `tenants_scanned: int = 0`
     - `has_more_tenants: bool = False`
     - `failed_employee_count: int = 0`
     - `failed_employees: list[AdminTenantAuditFailure] = []`

4. **[`backend/admin_chat_routes.py`](../backend/admin_chat_routes.py)**
   - Extracted shared helpers `_require_tenant_manager`, `_resolve_target_employees`, and `_scan_tenant_audit`.
   - Default strict behavior (`allow_partial: bool = False`): fails closed with `HTTP 503` whenever `tenant_client_manager is None`, an explicitly requested `employee_id` tenant DB is unready, or any tenant DB in scope fails.
   - Opt-in `allow_partial: bool = Query(default=False)` on `admin_list_conversations` and `admin_list_feedback`: returns `200 OK` with `partial=True`, `failed_employee_count`, and sanitized `failed_employees` metadata (never raw connection strings or secrets) when partial results are explicitly requested.
   - Fixed `admin_get_conversation` to raise `HTTP 503` (never false `404`) when a conversation is not found and any tenant DB in scope failed.
   - Fixed `total` to sum exact per-tenant `SELECT COUNT(*)` values matching filters across the target employee scope, and aligned SQL/Python tie-breaking (`updated_at.desc(), id.desc()` / `created_at.desc(), id.desc()` with `ensure_utc`).
   - Preserved `require_admin` RBAC (`403` for employees) and per-tenant isolation (`TenantConversation.employee_id == emp.id`).

5. **[`tests/test_phase36_security_admin_audit.py`](../tests/test_phase36_security_admin_audit.py)** *(new)*
   - `TestPhase36NeonTransportSecurity`: tests `http://` rejection, invalid URL rejection, `NEON_API_BASE_URL` env rejection, `https://` acceptance with `httpx.MockTransport` without making any network requests, and `test_provisioning_dispatcher_defaults_disabled_and_requires_explicit_opt_in` (missing config defaults to `False`, explicit `false` stays disabled, explicit `true` enables & starts/stops dispatcher, and `lifespan` starts zero dispatcher threads when disabled even with `NEON_API_KEY` configured).
   - `TestPhase36AdminAuditReliability`: tests fail-closed `503` on corrupt/unavailable/unready tenant DBs, opt-in `allow_partial=true` metadata, `503` instead of false `404` on `admin_get_conversation`, `503` on missing `tenant_client_manager`, `403` for non-admin callers, exact multi-employee `total` across small `limit`/`offset` pages, global sorting, filtering (`include_deleted`, `search`, `rating`), and `has_more_tenants` metadata.

6. **[`docs/PHASE36_SECURITY_ADMIN_HARDENING_REPORT.md`](PHASE36_SECURITY_ADMIN_HARDENING_REPORT.md)** *(this report)*

7. **[`.gitignore`](../.gitignore) & [`.env.example`](../.env.example)**
   - Root `.env.example` was previously ignored by `.env.*` in `.gitignore` and missing from Git history, causing `test_phase21_auth_and_db.py::test_05_audit_metadata_sanitizer_and_env_example` to fail.
   - Added `!.env.example` exception to `.gitignore` (keeping `.env` and `.env.*` ignored) and restored a placeholder-only `.env.example` containing zero credentials or secrets (with `MEMORY_ENABLED=false` and `TENANT_PROVISIONING_DISPATCHER_ENABLED=false` safe defaults).

---

## 3. Validation Results

| Suite Run | Collected | Passed | Failed | Skipped | Blocked | Elapsed | Notes |
|---|---:|---:|---:|---:|---:|---:|---|
| Final Provisioning-Safety & Config Regression (`test_phase36_security_admin_audit.py`, `test_phase34_neon_tenant_isolation.py`, `test_phase34_intelligent_employee_memory.py`, `test_phase21_auth_and_db.py`, `test_phase28_remediation.py`) | 52 | **52** | 0 | 0 | 0 | 87.58s | Executed after `tenant_provisioning_dispatcher_enabled=False` fix; 11 subtests passed; zero real Neon/Gemini/Mem0 calls |
| Prior Full Phase 36 + Phase 34 + Admin / Auth / API Regression (`test_phase36`..`test_phase32`, 9 modules) | 68 | **68** | 0 | 0 | 0 | 69.74s | Executed after `.env.example` fix; 11 subtests passed |
| Phase 34/35 Sandbox Offline Harnesses (`Phase34_Sandbox/scripts/test_phase35_preflight_tls.py`, `Phase34_Sandbox/scripts/phase34_app_validation_harness.py`) | 6 | **6** | 0 | 0 | 0 | 10.74s | Confirms zero regressions in sandbox harnesses |

---

## 4. Branch & Pre-Existing Docs Status

- **Fix branch:** `fix/phase34-security-admin-audit` (branched from `feature/phase34-intelligent-employee-memory` @ `9c016cb`). PR #3 was squash-merged into `feature/phase34-intelligent-employee-memory` as `7823c5daa4b4338451f3df2b73676778018ff302` on December 17, 2026. PR #2 remains open and unmerged into `master`; it now includes the Phase 36 hardening commit.
- **Pre-existing local docs:** `PROJECT_KNOWLEDGE_BASE.md` and `docs/PHASE35_LIVE_NEON_APP_SMOKE_PLAN.md` were not included in the Phase 36 PR changes. This report does not verify the current state of a developer's local working tree.

---

## 5. Remaining Security & Operational Concerns

1. **Tenant-window scanning scalability (`tenant_limit`/`tenant_offset`):** `admin_list_conversations` and `admin_list_feedback` still iterate up to `tenant_limit` employee databases per request (`allow_partial=False` fails closed if any tenant in that window is down). Across large fleets (>100 employees), global cross-tenant search/sort requires paging `tenant_offset` or introducing an explicit redacted metadata index if global search across hundreds of tenants is needed later.
2. **Frontend handling of `allow_partial`:** `AdminConversationsPage.tsx` and `AdminFeedbackPage.tsx` currently call the endpoints without `allow_partial=true`, so they will safely display an `ErrorBanner` (`503`) rather than silently showing incomplete audit data when a tenant DB is unreachable. A future UI enhancement could optionally surface a "Show partial results" toggle.
3. **Unchanged Phase 34/35 operational gates:** Live Neon Management API provisioning, permanent Mem0/Gemini activation (`MEMORY_ENABLED=false`), independent background worker/cron (`--reconcile-only`), and production migrations (`0006`/`0007`) remain out of scope and unexecuted.
