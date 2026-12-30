# Phase 115 — Private conversation-note runtime status

## Audit result

The private conversation-note model and service writer are present, and retention cleanup has synthetic regression coverage. However, repository-wide symbol searches and inspection of the employee chat and memory routes found no runtime call to `record_private_conversation_note()` and no runtime retrieval path for `TenantPrivateConversationNote`.

This means the table is currently dormant foundation code. It must not be described as an active cross-conversation recall feature.

## What is active today

- Employee conversation history is read from the authenticated employee's tenant-local conversation and message tables.
- Temporary task, plan, work-progress, and event memory is retrieved through the temporary-memory service.
- Permanent personal memory uses the employee's tenant-local memory service.
- The inspected chat flow passes the authenticated employee ID into the RAG path and holds the tenant lease for the request.

## Why activation is intentionally deferred

Wiring private notes into chat would change what personal context is collected and potentially what is sent to an external model. That requires an explicit product/privacy decision, not an automatic code change.

Before activation, define:
1. Eligible note content and whether creation requires user approval.
2. Whether raw conversation text is prohibited and summaries are preferred.
3. Whether notes remain local or may be included in external Gemini prompts.
4. Consent, secret redaction, access, deletion, and retention behavior.
5. Tests proving employee ownership, expiry exclusion, and deletion.

## Verification scope

Inspected `backend/temporary_memory_service.py`, `backend/tenant_models.py`, `backend/chat_routes.py`, `backend/memory_routes.py`, `backend/deletion_service.py`, and `docs/PHASE37_EMPLOYEE_CONTEXT_MEMORY.md`. Added synthetic tests separately for secret rejection, note length limits, 30-day cleanup, and employee-scoped purge.

No production or Preview database was queried or modified. No employee data, deployment settings, secrets, or paid services were touched.
