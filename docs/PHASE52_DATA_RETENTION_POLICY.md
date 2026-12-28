# Phase 52 — Data Inventory, Retention Schedule & Permanent Deletion Architecture

---

## 1. Complete Employee & Knowledge Data Map

### A. Control-Plane PostgreSQL Database (`warpdrive-assistant`)
| Table | Data Stored | Employee PII? | Existing Auto-Expiry | Deletion / Retention Mechanism |
|---|---|---|---|---|
| `users` | `id`, `email`, `full_name`, Argon2id `password_hash`, `role`, `is_active`, `token_version`, encrypted TOTP MFA secret & enrollment timestamps | **Yes** | None | Admin permanent offboarding removes `users` row (`is_active=false` + `token_version` bump first); password/TOTP hashes deleted. **Retention policy decision required** for inactive account max age. |
| `admin_mfa_recovery_codes` | SHA-256 recovery code hashes per admin | Admin only | Single-use consumed | Deleted on MFA disable, recovery code regeneration, or cascade on user delete. |
| `invitations` | Invited `email`, SHA-256 `token_hash` & `activation_code_hash`, attempts | **Yes** (`email`) | Expires (`INVITATION_TOKEN_EXPIRE_HOURS`) | Purged on permanent offboarding of that email. **Policy decision required** for expired/revoked invite TTL cleanup. |
| `refresh_tokens` | SHA-256 `token_hash`, `expires_at`, `revoked_at` | Pseudonymous (`user_id`) | `REFRESH_TOKEN_EXPIRE_DAYS` | Revoked immediately on logout/suspend/MFA change/offboarding; rows purged on permanent user delete. |
| `security_rate_limit_events` | Bucket key (may embed IP/email/UUID), timestamps | Transient | **`expires_at` window** | Automatically pruned on write/check once `expires_at <= now` (bounded DB retention). |
| `audit_logs` | Security/admin actions, sanitized metadata (`[REDACTED]` secrets) | Optional metadata (`employee_email`) | None | `actor_user_id` set `NULL` on delete; offboarding scrubs/redacts target PII metadata while preserving immutable anonymized audit trail. **Policy decision required** (e.g., 1–7 year compliance archive). |
| `usage_events` | Provider, model, latency, token counts, aggregate feedback status | Pseudonymous (`employee_id`) | None | Purged on permanent employee offboarding (`dry_run` preview + irreversible execution). |
| `employee_tenant_databases` & `tenant_provisioning_jobs` | Neon project/branch/endpoint IDs, AES-256-GCM encrypted connection URI | Links `employee_id` to tenant DB | None | Deleted on permanent offboarding; Neon project decommissioned via `NeonManagementClient.delete_project` when configured and requested. |
| `documents`, `document_chunks`, `document_blobs` | Uploaded company PDF/DOCX/TXT bytes (`BYTEA`), extracted text, 768-d vectors | **No** (org policies) | None (`deleted` status) | Admin `DELETE /api/admin/documents/{id}` removes `DocumentBlob` bytes & `DocumentChunk` rows; `permanent=true` removes metadata tombstone (preserving tenant citation snapshots). |

### B. Dedicated Per-Employee Neon Tenant Database (`backend/tenant_models.py`)
| Table | Data Stored | Enforced Retention Limit | Permanent Deletion Path |
|---|---|---|---|
| `tenant_permanent_memories` | Durable personal profile facts (`profile_key`, `memory_content`) | **No auto-expiry** (**Policy decision required**) | Individual `DELETE /api/memories/{id}`, Employee self-service `DELETE /api/chat/me/data`, Admin `POST /api/admin/employees/{id}/offboard`. |
| `tenant_temporary_memories` | Tasks, plans, work progress, events | **Verified 30-day maximum (`MAX_TEMPORARY_MEMORY_DAYS=30`)**; pruned on read | Auto-pruned after expiry + self-service & Admin offboarding purge. |
| `tenant_private_conversation_notes` | Private recall notes | **30-day maximum**; pruned on read | Auto-pruned after 30 days + self-service & Admin offboarding purge. |
| `tenant_conversations`, `tenant_messages`, `tenant_message_citations`, `tenant_feedback` | Prompts, assistant answers, citation snapshots, helpful/unhelpful ratings | Soft-deleted conversations hidden from employee UI, retained for Admin audit until purged (**Policy decision required** for audit horizon) | Self-service `DELETE /api/chat/me/data` (purges employee tenant chat/memories while leaving anonymized usage counts or offboarding) and Admin `POST /api/admin/employees/{id}/offboard` (complete purge across all 7 tenant tables + Neon project deletion). |

---

## 2. Implemented Deletion & Safety Controls

1. **Dry-Run Deletion Preview (`dry_run=True`):** Both Employee self-service (`DELETE /api/chat/me/data?dry_run=true`) and Admin offboarding (`POST /api/admin/employees/{id}/offboard` with `dry_run=true` default) return exact per-table record counts before any destructive write occurs.
2. **Idempotency:** Repeating self-service purge on an already-empty tenant DB or re-invoking Admin offboarding succeeds idempotently with `0` deleted counts and `already_deleted` metadata rather than failing.
3. **Active Session & Pool Eviction:** Permanent deletion increments `token_version`, revokes all refresh tokens, and calls `TenantClientManager.evict_tenant(employee_id)` before/after Neon project deletion.
4. **Neon Project Decommission (`NeonManagementClient.delete_project`):** Treats HTTP `404` as already deleted for safe retry/idempotency; never invoked automatically against Production/Preview sandboxes without explicit Admin action.

---

## 3. Retention Policy Decisions Pending Owner Sign-Off

Where no approved business/legal duration exists yet:
1. **Employee chat conversations & audit visibility window** (for example, 90 / 180 / 365 days auto-purge after soft-deletion).
2. **Permanent profile memories** maximum inactivity TTL (for example, purge 180 days after last login or account suspension).
3. **Audit log & usage telemetry retention horizon** (for example, 1 year immutable compliance retention).
4. **Offboarded employee Neon project grace window** (immediate decommission vs 7-day suspension hold before permanent `delete_project`).
