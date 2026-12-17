# Phase 34 — Full Physical Neon Database-Per-Employee Architecture & Migration Plan

## 1. Architecture Overview

WarpDrive Assistant implements **full employee-data physical isolation**: one dedicated **Neon project and PostgreSQL database per active employee/account** (project per tenant, not branches and not shared tables). Every employee's chat transcripts, citations snapshots, feedback, private conversation notes, temporary memories, and permanent Mem0 `pgvector` memories reside exclusively inside that employee's dedicated Neon project.

### Four Separate Prompt Context Sources

1. **Current conversation context (tenant DB):** Loaded from the employee's `tenant_conversations` / `tenant_messages` history inside their dedicated Neon DB.
2. **Temporary employee memory (tenant DB):** Short-term tasks, plans, events, and work progress stored in `tenant_temporary_memories` (7-day default retention, extended to `23:59:59 UTC` on `event_at` for future events, relevance-filtered on retrieval), plus `tenant_private_conversation_notes`.
3. **Permanent employee memory (tenant DB):** Mem0 OSS (`pgvector` + Gemini embeddings/extraction) stored in that employee's isolated Neon PostgreSQL database.
4. **Company-policy RAG context (control-plane DB):** Approved company documents & `document_chunks` remain strictly in the central control-plane/knowledge PostgreSQL database. Personal memory never establishes company policies, entitlements, deadlines, or manager approvals.

---

## 2. Data Placement (Source of Truth)

| Data Domain | Physical Location | Boundary & Constraints |
|---|---|---|
| Users, password hashes, roles, invitations, activation codes, refresh tokens | Central control-plane Neon project | Central RBAC + JWT session |
| Approved company documents, `document_chunks`, `document_blobs` | Central control-plane Neon project | Shared read-only policy RAG source |
| `employee_tenant_databases`, `tenant_provisioning_jobs` outbox | Central control-plane Neon project | AES-256-GCM encrypted connection URIs (`employee_id` AAD); `NEON_API_KEY` server-side only |
| Immutable `audit_logs` & aggregate `usage_events` telemetry | Central control-plane Neon project | Redacted operational counters/ratings only (`feedback_rating`, token counts, latency); zero chat text, prompts, replies, or FKs to tenant conversations/messages |
| `tenant_conversations`, `tenant_messages`, `tenant_message_citations`, `tenant_feedback` | Dedicated employee Neon project (`neondb`) | Complete employee chat history, soft-delete state, immutable document/chunk citation snapshots; zero cross-DB FKs |
| `tenant_temporary_memories`, `tenant_private_conversation_notes`, Mem0 `pgvector` (`employee_memories`), `tenant_schema_migrations` | Dedicated employee Neon project (`neondb`) | Isolated per-employee storage, independent schema versioning |

---

## 3. Migration Plan (Control-Plane & Tenant-Local)

1. **Central control-plane schema (`alembic/`):**
   - `20261216_0006_phase34_tenant_registry`: Creates `employee_tenant_databases` and `tenant_provisioning_jobs` (retiring shared `employee_temporary_memories`).
   - `20261216_0007_phase34_usage_fk_decouple`: Drops cross-DB foreign keys from `usage_events.conversation_id` and `usage_events.message_id` (storing opaque UUID identifiers only) and adds nullable aggregate `usage_events.feedback_rating` so `admin_analytics_routes` reads purely from `UsageEvent` without querying central `messages`/`feedback` or tenant chat text. Legacy central `conversations`/`messages`/`message_citations`/`feedback` tables are untouched in historical migrations and unused at runtime.
2. **Tenant-local schema (`backend/tenant_migrations.py`):**
   - Versioned independently inside each employee DB via `tenant_schema_migrations`:
     - `0001_tenant_initial`: `vector` extension + `tenant_temporary_memories`.
     - `0002_tenant_private_context`: `tenant_private_conversation_notes`.
     - `0003_tenant_full_chat_history`: `tenant_conversations`, `tenant_messages`, `tenant_message_citations`, `tenant_feedback` (with intra-tenant FKs only; `employee_id`, `document_id`, `chunk_id` stored as immutable metadata without cross-DB FKs).
   - Existing `0002_tenant_private_context` tenants upgrade cleanly to `0003_tenant_full_chat_history` on resolution without rewriting historical migrations.
3. **Bootstrap, Non-Blocking Provisioning & Historical Chat Cutover:**
   - **Non-blocking account activation:** `/api/auth/invitations/accept` and `/api/auth/employee/activate` commit the durable `employee_tenant_databases` + `tenant_provisioning_jobs` outbox entry (`provisioning_status="pending"`), wake the async background `TenantProvisioningDispatcher` without calling Neon synchronously in the HTTP request path, and return `tenant_provisioning_status`. Chat endpoints (`/api/chat/*`) fail closed with `HTTP 503` until provisioning reaches `"ready"`.
   - **Idempotent provisioning CLI:** `python -m backend.bootstrap_tenant_dbs [--include-admins]` provisions and migrates any existing active accounts without duplicating Neon projects.
   - **Historical chat backfill & cutover procedure (`backend/backfill_tenant_chat.py`):**
     1. Upgrade control-plane DB schema (`alembic upgrade head`) and bootstrap active tenant DBs (`python -m backend.bootstrap_tenant_dbs`).
     2. Run dry-run backfill verification first (default safe mode): `python -m backend.backfill_tenant_chat`.
     3. Execute idempotent per-employee backfill (strictly gated per `employee_id`, preserving original UUIDs, timestamps, soft-delete states, citation snapshots, and feedback): `python -m backend.backfill_tenant_chat --execute`.
     4. Re-run `python -m backend.backfill_tenant_chat` (or `--execute`) to confirm `conversations_inserted=0` and zero errors before verifying admin transcript views.
     5. Control-plane downgrade (`alembic downgrade 20261216_0006`) safely `NULL`s only tenant-only `usage_events.conversation_id` / `message_id` references absent from central `conversations` / `messages` before restoring central FKs.

---

## 4. Provisioning Readiness, Concurrency, Security & Single-Flight Guarantees

- **Neon Project Readiness Polling:** `NeonManagementClient` polls `operations` (until `finished`), root branch (`current_state == 'ready'`), and read-write compute endpoint (`current_state in {'active', 'idle'}`) within a bounded timeout (`NEON_READINESS_TIMEOUT_SECONDS`, default `30s`) before running tenant migrations; incomplete state raises a retryable `NeonAPIError` without losing `neon_project_id`.
- **Atomic Lease/Lock Outbox Claiming:** `TenantProvisioningService` claims due `tenant_provisioning_jobs` atomically (`SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL plus conditional `UPDATE` checking `status IN ('pending', 'failed')` or expired `locked_at` lease), preventing duplicate Neon project creation across concurrent workers.
- **Automatic Background Retry Dispatcher & Production Worker/Cron Requirement:** FastAPI lifespan runs an asynchronous daemon `TenantProvisioningDispatcher` waking on enqueue (`wake()`) and polling due `pending`/eligible `failed` jobs cleanly on a configurable interval (`TENANT_PROVISIONING_DISPATCH_INTERVAL_SECONDS`, default `15s`) and stopping cleanly on shutdown. Future-retry failed jobs (`next_retry_at > now`) are excluded in SQL before applying batch `LIMIT` to prevent queue starvation.
  - **Production Render Worker / External Cron Requirement:** Because the in-process dispatcher lives inside the FastAPI web-service process, unattended retries only run while the web instance stays awake. If a Neon outage coincides with instance spin-down or Render Free/Starter inactivity sleep, queued or failed jobs will wait until traffic wakes the API or an independent always-on Render Background Worker / external Cron Job runs `python -m backend.bootstrap_tenant_dbs --reconcile-only`. **Production deployments MUST provision an independent worker or scheduled cron job** invoking `--reconcile-only` for guaranteed unattended recovery.
- **Reference-Counted Single-Flight Client Cache & Lazy Admin Iteration:** `TenantClientManager` uses per-employee `threading.RLock` single-flight initialization paired with reference-counted active-use leases (`lease_for_employee`), a bounded LRU cache (`TENANT_POOL_MAX_CACHED_CLIENTS`, default `16`), and deferred resource disposal so LRU eviction never closes an SQLAlchemy engine or Mem0 pool while another request is actively using it. Global admin transcript routes iterate one ready tenant at a time via lazy leasing and record a redacted `admin.conversation_viewed` `AuditLog` entry without logging transcript text.
- **Encryption, Identity & Suspension:** Connection URIs use AES-256-GCM (`TENANT_SECRET_ENCRYPTION_KEY`) bound to AAD `tenant:<employee_id>`. Identity comes exclusively from server-verified `current_user.id` (`404` for any conversation/message ID absent from the caller's tenant DB). Account suspension sets `access_status='suspended'` and evicts cached clients immediately while preserving the Neon project/data.

---

## 5. Neon Plan & Capacity Reality (as of December 16, 2026)

Because each active account owns **1 Neon project**:
- **Neon Free Plan:** 100 projects per organization, per-project usage limits, **20 GB combined Postgres storage** ceiling.
- **Neon Launch Plan:** **100 projects** per organization.
- **Neon Scale Plan:** **1,000-project** soft limit per organization.
- **Large Fleet Scaling:** Normal Free/Launch/Scale plans do **not** support 500,000 projects automatically. Scaling beyond 100 / 1,000 employees requires upgrading to Neon's **Agent Plan** (designed for agent/embedded database-per-tenant workloads with unlimited projects and a sponsored free tier) or a custom Neon Enterprise agreement.
- **`MEMORY_ENABLED` Default:** Remains `false` by default in code and settings until explicit rollout.
