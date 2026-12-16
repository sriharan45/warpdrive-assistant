# Phase 34 — Physical Neon Database-Per-Employee Architecture & Migration Plan

## 1. Architecture Overview

WarpDrive Assistant isolates employee personal memory using a **one dedicated Neon project and PostgreSQL database per active employee/account** model (Neon Embedded Postgres pattern — **project per tenant**, not branch per tenant and not shared tables).

### Four Separate Context Sources Preserved

1. **Current conversation context:** Control-plane conversation history turns (`history_turns`) + current user prompt.
2. **Temporary employee memory (tenant DB):** Short-term tasks, plans, events, and work progress stored in `tenant_temporary_memories` (default 7-day retention, extended to event-day end `23:59:59 UTC` for future events, relevance-filtered on retrieval), plus `tenant_private_conversation_notes` inside the employee's dedicated tenant database.
3. **Permanent employee memory (tenant DB):** Mem0 OSS (`pgvector` + Gemini embeddings/extraction) stored in that employee's own isolated Neon PostgreSQL database.
4. **Company-policy RAG context (control-plane DB):** Approved company documents & `document_chunks` remain strictly in the central control-plane/knowledge PostgreSQL database. Personal memory never establishes company policies, entitlements, notice deadlines, or manager approvals.

---

## 2. Control-Plane vs. Tenant Database Placement

| Data Domain | Physical Location | Access / Isolation |
|---|---|---|
| Users, roles, invitations, activation codes, refresh tokens, audit logs | Central control-plane Neon project | Central RBAC + JWT session |
| Approved company documents, chunks, blobs, shared RAG vectors | Central control-plane Neon project | Read by RAG pipeline only |
| Tenant registry (`employee_tenant_databases`) & durable outbox (`tenant_provisioning_jobs`) | Central control-plane Neon project | Server-side only; URIs encrypted at rest with AES-256-GCM + `employee_id` AAD |
| Permanent Mem0 vectors (`employee_memories`), `tenant_temporary_memories`, `tenant_private_conversation_notes`, `tenant_schema_migrations` | Dedicated per-employee Neon project (`neondb`) | Dedicated project/compute/connection string per active employee, routed strictly by `current_user.id` |

Cross-database foreign keys to control-plane `users` or `conversations` are eliminated inside tenant databases; `employee_id` and `source_conversation_id` are stored purely as immutable UUID metadata.

---

## 3. Migration Plan (Retiring Shared Storage)

1. **Retire shared Phase 34 temporary table:**
   - Because Phase 34 (`employee_temporary_memories` + custom-GUC RLS) was developed on `feature/phase34-intelligent-employee-memory` prior to merge to `master` (`20261203_0005`), replace the central control-plane migration `20261216_0006` with `20261216_0006_phase34_tenant_registry.py` creating `employee_tenant_databases` and `tenant_provisioning_jobs`.
   - Remove `EmployeeTemporaryMemory` and PostgreSQL session-GUC RLS code (`SET LOCAL app.current_employee_id`) from the central control-plane backend. Previously identified RLS limitation (a shared DB session GUC cannot isolate against arbitrary SQL using shared DB credentials) is eliminated by moving to physical database isolation per employee.
2. **Retire shared Phase 33 Mem0 collection:**
   - Remove control-plane Mem0 client initialization from `backend/lifespan.py`. All runtime Mem0 reads/writes route strictly through `TenantClientManager` to the authenticated employee's dedicated Neon PostgreSQL database.
   - Any legacy development rows in a control-plane `employee_memories` table are never queried in production; existing active test accounts are provisioned cleanly via the idempotent CLI `python -m backend.bootstrap_tenant_dbs`.
3. **Provisioning & Lifecycle:**
   - **Never on invitation issuance:** Creating/resending an invitation does not allocate a Neon project.
   - **On account activation only:** `/api/auth/invitations/accept` and `/api/auth/employee/activate` enqueue a durable `tenant_provisioning_jobs` outbox record (`idempotency_key="provision:<employee_id>"`) in the same DB transaction, then invoke idempotent Neon project creation + tenant schema migration (`0001_tenant_initial` -> `0002_tenant_private_context`).
   - **Reconciliation & retry safety:** `NeonManagementClient.ensure_employee_project` checks stored `neon_project_id` and deterministic project name `warpdrive-emp-<uuid16>` before calling `POST /projects`, preventing duplicate projects on retries or restarts.
   - **Suspension without deletion:** `/api/admin/employees/{user_id}/suspend` marks `access_status='suspended'` and evicts cached tenant pools while preserving the Neon project and data; `/reactivate` restores access cleanly.

---

## 4. Security Controls

- **Encryption at rest:** Connection URIs are encrypted with AES-256-GCM (`TENANT_SECRET_ENCRYPTION_KEY`) bound to AAD `tenant:<employee_id>` (`backend/tenant_crypto.py`) so ciphertext cannot be read without the key or transplanted across employee rows.
- **No secret leakage:** `NEON_API_KEY` and decrypted URIs never leave the backend, never appear in API responses, and are redacted from error/log strings (`redact_connection_uris`).
- **Authenticated identity only:** Tenant resolution keys exclusively off server-validated `current_user.id`; client-supplied IDs are never accepted.
- **Bounded client pools:** `TenantClientManager` maintains a thread-safe bounded LRU cache (`TENANT_POOL_MAX_CACHED_CLIENTS`, default `16`) with small per-tenant pools (`pool_size=1`, `max_overflow=1`, Mem0 `maxconn=2`), disposing evicted engines and PGVector pools cleanly.
- **Feature flag safety:** `MEMORY_ENABLED` remains `false` by default until production provisioning keys, encryption keys, and capacity plan are enabled.

---

## 5. Neon Plan & Capacity Reality (as of December 16, 2026)

Because each active personal-memory user consumes **1 Neon project**:

- **Neon Free Plan:** 100 projects per organization, subject to per-project compute/usage limits and a **20 GB combined Postgres storage** ceiling across the organization.
- **Neon Launch Plan:** Remains at **100 projects** per organization.
- **Neon Scale Plan:** **1,000-project** soft limit per organization.
- **Large Fleet Scaling (1,000+ to 100,000+ employees):** Normal Free/Launch/Scale plans do **not** automatically support 500,000 tenant projects. Scaling beyond 100 / 1,000 employees requires upgrading to Neon's **Agent Plan** (designed for agent/embedded database-per-tenant workloads with unlimited projects and a sponsored free tier) or a custom Neon Enterprise agreement.
