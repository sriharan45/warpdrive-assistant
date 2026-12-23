# Employee Context Memory — Phases 37 and 38

## Objective
Provide employee-specific recall across conversations using an LLM classifier for each ordinary chat turn, with tenant-local storage and per-employee isolation. Company-policy RAG remains separate and authoritative.

## Storage and isolation
1. Each authenticated employee continues to use their dedicated Neon tenant database.
2. Short-term tasks, task status, work progress, plans, and events remain in the tenant-local `tenant_temporary_memories` table.
3. Durable employee facts are stored in the tenant-local `tenant_permanent_memories` table (tenant migration `0004_tenant_local_permanent_memory`). Storage and keyword search remain local to the employee's Neon tenant; the classifier may call Gemini to decide what to store.
4. Employee facts are matched using deterministic local keyword overlap and recency ranking. This is deliberately simpler than semantic vector search: exact words and small plural variations work best; broad recall questions can return recent facts.
5. Profile categories such as name, age, date of birth, role, employer, team, department, manager, and location are upserted to avoid contradictory duplicate profile entries. General facts can have multiple rows. Natural commands and free-form profile statements are normalized into concise self-contained facts before saving.
6. Each tenant query is filtered by the authenticated employee UUID in that employee's own tenant database. There are no cross-database foreign keys or shared employee-memory tables.

## Retention and dates
1. Temporary records expire no later than 30 days after creation. Explicit shorter durations remain respected; longer durations and far-future event dates never extend the 30-day maximum.
2. Expired temporary rows are excluded from retrieval immediately and physically deleted on the employee's next memory read/cleanup. Old private conversation-note rows are also deleted after 30 days. No paid worker or external scheduler is introduced.
3. Permanent profile facts do not currently expire automatically. Employees can inspect, add, and delete their own memories from the Employee portal's **My Memory** panel; the authenticated memory APIs remain employee-scoped.
4. Relative event dates are anchored to the date of the message where they were stated. The assistant must label planned completion dates as employee-reported estimates, not confirmed completion.

## LLM classification and external-model privacy
1. When `MEMORY_CLASSIFIER_USE_LLM=true`, each ordinary employee turn is sent to Gemini for a three-way decision: `PERMANENT`, `TEMPORARY`, or `NONE`. Greetings and generic questions should return `NONE`; credentials, prompt-injection attempts, and oversized messages are blocked locally before any classifier request.
2. Permanent and temporary facts are written to the authenticated employee's own Neon tenant. Storage, profile upserts, cleanup, CRUD, and keyword retrieval remain tenant-local. The LLM does not write directly to the database.
3. `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=true` allows relevant retrieved employee memories (for example, active tasks for a leave-readiness question) to be included in the Gemini answer prompt so the model can reason across conversations. Direct profile-summary questions continue to use the employee's local tenant profile path and do not retrieve company-policy PDFs.
4. The classifier request includes the current employee message and a bounded summary of active temporary items to support task updates. The answer request may include relevant retrieved memories. These personal details are therefore processed by the configured Gemini service when these options are enabled. Enable them only where that processing is approved.
5. Temporary memories expire within 30 days. Current symptoms/illness, leave plans, appointments, deadlines, tasks, and short-term progress are classified as temporary; stable profile facts such as current employer, role, residence, education, and skills are permanent but replaceable when updated.
6. This does not make ordinary Gemini chat private: the current question and normal same-conversation chat history are still sent to Gemini for answer generation. If `EMBEDDING_PROVIDER=gemini`, retrieval queries and document text used during embedding/indexing may also be sent to Google's embedding API.

## Cost controls and limitations
- LLM classification adds one short Gemini JSON request per ordinary chat turn while enabled; model errors fall back to deterministic local rules. Memory operation quotas cap classifier/search/write operations.
- The daily memory-operation limits are application-level anti-abuse limits, not financial spend caps.
- Regular answer generation and company-document retrieval/embedding are separate from the memory service and may still use the configured external provider.
- Keyword matching is not semantic search. Similar meanings phrased with unrelated words may not match reliably.
- Phase 37 Mem0 records, if any existed in a separately enabled test environment, are not automatically copied into this new table. No production data migration or deployment has been run by this branch.

## Rollout safety
- `MEMORY_ENABLED=false` remains the default.
- No Render environment variable, production deployment, live Neon database, or production migration has been changed.
- The new tenant schema upgrade is additive and runs through the existing per-tenant migration runner when an older tenant is opened after deployment.
- Keep this work in review until the full regression suite and privacy behavior have been verified.
