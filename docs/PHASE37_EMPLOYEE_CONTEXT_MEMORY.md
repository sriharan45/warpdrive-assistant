# Employee Context Memory — Phases 37 and 38

## Objective
Provide employee-specific recall across conversations without using a hosted memory LLM, hosted embeddings, or an external vector service. Company-policy RAG remains separate and authoritative.

## Storage and isolation
1. Each authenticated employee continues to use their dedicated Neon tenant database.
2. Short-term tasks, task status, work progress, plans, and events remain in the tenant-local `tenant_temporary_memories` table.
3. Durable employee facts are stored in the new tenant-local `tenant_permanent_memories` table (tenant migration `0004_tenant_local_permanent_memory`). No Mem0, Gemini, embedding API, or network request is used for memory storage or search.
4. Employee facts are matched using deterministic local keyword overlap and recency ranking. This is deliberately simpler than semantic vector search: exact words and small plural variations work best; broad recall questions can return recent facts.
5. Profile categories such as name, role, team, department, manager, and location are upserted to avoid contradictory duplicate profile entries. General facts can have multiple rows. Natural commands such as `remember my name as Sriharan` are normalized into canonical profile facts before saving.
6. Each tenant query is filtered by the authenticated employee UUID in that employee's own tenant database. There are no cross-database foreign keys or shared employee-memory tables.

## Retention and dates
1. Temporary records expire no later than 30 days after creation. Explicit shorter durations remain respected; longer durations and far-future event dates never extend the 30-day maximum.
2. Expired temporary rows are excluded from retrieval immediately and physically deleted on the employee's next memory read/cleanup. Old private conversation-note rows are also deleted after 30 days. No paid worker or external scheduler is introduced.
3. Permanent profile facts do not currently expire automatically. Employees can inspect, add, and delete their own memories from the Employee portal's **My Memory** panel; the authenticated memory APIs remain employee-scoped.
4. Relative event dates are anchored to the date of the message where they were stated. The assistant must label planned completion dates as employee-reported estimates, not confirmed completion.

## Local processing and external-model privacy
1. The Phase 38 permanent-memory service performs writes, reads, updates, deletes, and keyword search only against the active employee's tenant SQL database.
2. The memory classifier is forced to deterministic local rules. The legacy `MEMORY_CLASSIFIER_USE_LLM` setting is retained for compatibility but ignored.
3. `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=false` by default prevents saved permanent and temporary memory records from being inserted into prompts sent to external LLMs such as Gemini. Setting it to true explicitly permits that transfer and should only be done after privacy approval.
4. Direct personal-memory recall questions (for example, "What is my role?" or "What did I tell you earlier?") are answered by a deterministic local response path before vector retrieval or model generation. That path reads only the active employee's tenant DB and does not call Gemini embeddings or Gemini generation.
5. Other personalized planning questions are not given stored personal-memory context when the answer provider is external and the default privacy setting is active. Use an approved local answer model or an explicitly approved external-data configuration before enabling memory-assisted planning with Gemini.
6. This guard does not make ordinary Gemini chat private: the current question and normal same-conversation chat history are still sent to Gemini for answer generation. If `EMBEDDING_PROVIDER=gemini`, the retrieval query and document text used during embedding/indexing may also be sent to Google's embedding API. Users must not enter sensitive or confidential data into those external paths unless their organization has approved the provider and data-use terms.

## Cost controls and limitations
- Phase 38 memory storage, extraction, and retrieval do not call a hosted model or embedding provider, so they add no Gemini memory API usage.
- The daily memory-operation limits are application-level anti-abuse limits, not financial spend caps.
- Regular answer generation and company-document retrieval/embedding are separate from the memory service and may still use the configured external provider.
- Keyword matching is not semantic search. Similar meanings phrased with unrelated words may not match reliably.
- Phase 37 Mem0 records, if any existed in a separately enabled test environment, are not automatically copied into this new table. No production data migration or deployment has been run by this branch.

## Rollout safety
- `MEMORY_ENABLED=false` remains the default.
- No Render environment variable, production deployment, live Neon database, or production migration has been changed.
- The new tenant schema upgrade is additive and runs through the existing per-tenant migration runner when an older tenant is opened after deployment.
- Keep this work in review until the full regression suite and privacy behavior have been verified.
