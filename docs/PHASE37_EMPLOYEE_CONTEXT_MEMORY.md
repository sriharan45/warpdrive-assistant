# Phase 37 — Employee Context Memory and Controlled Retrieval

## Objective
Make employee-specific memory useful for follow-up reasoning across conversations while keeping approved company policy evidence separate and authoritative.

## Context flow
1. Each authenticated employee continues to use their dedicated Neon tenant database.
2. Short-term tasks, task status, work progress, plans, and events are stored in `tenant_temporary_memories`.
3. Temporary records expire no later than 30 days after creation. Explicit shorter durations remain respected; longer durations and far-future event dates never extend the 30-day maximum.
4. Expired temporary rows are excluded from retrieval immediately and are physically deleted when the employee's next memory read/cleanup runs. Old private conversation-note rows are also deleted after 30 days. No paid worker or external scheduler is introduced.
5. Permanent employee facts continue to use Mem0 OSS in that employee's tenant database. Permanent memories have no TTL.
6. Mem0 semantic search is invoked for clear personal-memory recall and personalized planning questions (for example, "What is my name?", "What did I tell you earlier?", or "Can I take Friday off?"). Leave-readiness questions also use the tenant-local temporary-memory retriever, including cross-domain retrieval of active task/work memories even when the current question shares no keywords with the original task message.
7. The RAG prompt receives the current question, recorded task dates/status, permanent memory where relevant, and approved policy excerpts separately. Personal memories never establish company policy, task completion, or manager approval. The model must use policy excerpts for leave notice periods, eligibility, and approval requirements.

## Relative dates
The deterministic classifier resolves explicit ISO dates, month/day dates, simple relative durations such as "in 8 days" / "after 10 days", and weekday deadlines. Each relative date is anchored to the date of the message where it was stated: the original message date for stored task deadlines, and the current reference date for a relative date in the current question. The assistant can compare the stored expected completion date with a later leave date, but must label the result as an employee-reported estimate and not as confirmed completion.

## Gemini usage controls
- `MEMORY_CLASSIFIER_USE_LLM=false` by default prevents an additional Gemini classification request for each eligible employee message. The deterministic classifier is used instead.
- Mem0 still uses Gemini embeddings for semantic search and writes (with `infer=False` on writes to avoid Mem0's additional LLM extraction request).
- `MEMORY_API_DAILY_CALLS_PER_EMPLOYEE_LIMIT=20` and `MEMORY_API_DAILY_CALLS_GLOBAL_LIMIT=100` are application-level daily operation caps for optional Mem0/classifier calls. Content is not stored in the counter rows; they are recorded in existing control-plane `usage_events` using `model_name=memory:<operation>`.
- These are operation-count limits, not a hard financial spend guarantee. A Mem0 operation may make multiple provider requests, and the caps do not include normal RAG embedding calls or normal answer-generation calls. Google AI Studio quotas/billing controls and an approved data-use tier are still required before production activation.

## Rollout safety
- `MEMORY_ENABLED` remains false by default.
- No production environment variable, Render deploy, live tenant database, or production migration is changed by this phase.
- No tenant schema migration is required; the existing Phase 34 tables are reused.
- Keep the feature branch and run isolated tests before merging or enabling the feature in production.
