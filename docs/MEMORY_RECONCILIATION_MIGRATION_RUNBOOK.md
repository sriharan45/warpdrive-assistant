# Memory Reconciliation & Migration Runbook

**Status:** Engineering safety specification; no live data migration has been executed.
**Scope:** Legacy Mem0 OSS records to the current per-employee SQL memory store.
**Budget:** ₹0. **Data:** synthetic fixtures only until privacy approval.

## 1. Current architecture and evidence

- The active permanent-memory implementation is `LocalTenantEmployeeMemoryService` in `backend/local_memory_service.py`.
- Permanent facts are stored in `tenant_permanent_memories` in each employee's dedicated tenant database.
- Stable profile categories are unique per employee and are updated through profile-key upserts.
- Temporary tasks and work-progress items remain in `tenant_temporary_memories`; they are not part of this migration.
- The legacy Mem0 service exists in `backend/memory_service.py`, but is disabled in the current safe configuration and depends on Gemini/PGVector.
- Existing Phase 37 documentation explicitly states that legacy Mem0 records are not automatically copied into the current SQL table.

This repository evidence does **not** prove that any legacy Mem0 records exist in a particular tenant database. A migration must begin with a read-only inventory, not an assumption.

## 2. Non-negotiable safeguards

1. Resolve the employee identity from the authenticated tenant registry; never accept a caller-supplied employee ID as an authorization boundary.
2. Open only that employee's dedicated tenant database. Never aggregate or join memory content across tenant databases.
3. Do not send source memories to Gemini, Mem0 cloud services, or any other external model during export, reconciliation, or import.
4. Do not migrate temporary tasks, conversation transcripts, assistant answers, policy claims, secrets, credentials, or prompt-injection instructions as durable facts.
5. Keep the source records unchanged. The first pass is read-only and produces counts and conflict classifications.
6. Never auto-resolve contradictory profile facts. Conflicts require employee review or an explicit approved source-of-truth rule.
7. Do not delete legacy records as part of import. Source cleanup is a separate, explicitly approved operation after verified backup and acceptance.
8. Keep `MEMORY_ENABLED=false` and all external-memory flags false until the privacy gate is approved.

## 3. Required migration stages

### Stage A — Read-only inventory

For each tenant, record only:
- tenant identifier (opaque internal UUID in restricted operational output);
- legacy store/table/schema version;
- source row count;
- count of records with valid employee ownership;
- count of malformed, empty, secret-like, or unsupported records;
- count of exact duplicates;
- count of profile-key conflicts;
- count of records eligible for review.

Do not print memory text, embeddings, credentials, database URLs, or API keys in logs or CI artifacts.

If the legacy store/table is absent or empty, record `legacy_records=0` and mark that tenant as a no-op. Do not fabricate migrated records.

### Stage B — Deterministic reconciliation

Normalize whitespace and compare case-insensitive exact content within the same employee tenant.

- Exact match already present: classify as `duplicate_skip`.
- New non-profile fact: classify as `candidate_add`.
- New profile category with no existing value: classify as `candidate_add`.
- Existing profile category with different content: classify as `conflict_review`; do not overwrite.
- Missing/invalid ownership, empty text, secret-like text, unsupported metadata, or policy-like content: classify as `reject`.
- Duplicate source rows: retain one candidate and report the duplicate count.

The reconciler must be deterministic and idempotent: the same source and target snapshot must produce the same plan.

### Stage C — Dry-run review

Generate a machine-readable plan containing opaque source IDs, classification, target profile key, and a stable content digest. The default command mode must be dry-run. The plan must not contain raw memory text or vector values.

No writes are allowed in dry-run mode.

### Stage D — Controlled import

Only after owner approval of the reviewed plan:
- import only `candidate_add` rows into the same employee tenant;
- use a transaction per tenant;
- preserve source provenance and original recorded date where valid;
- use a migration marker/source value so reruns are idempotent;
- enforce existing `(employee_id, profile_key)` uniqueness;
- abort the tenant transaction if ownership or uniqueness invariants fail;
- never overwrite `conflict_review` rows automatically.

### Stage E — Verification and rollback

Verify per tenant:
- imported count equals approved candidate count;
- duplicate skips and rejected rows match the dry-run plan;
- no cross-tenant records exist;
- no source rows were modified;
- a second dry-run reports zero new candidates;
- normal local-memory, RAG citation, policy-abstention, and temporary-memory tests pass.

Rollback must delete only rows carrying the migration's unique provenance marker, and only from the same tenant database. Do not use a broad content-based delete.

## 4. Required automated regression cases

- no legacy store/table and empty source are safe no-ops;
- exact duplicates are skipped case-insensitively;
- profile conflicts are reported and never overwrite current facts;
- malformed ownership and cross-employee records are rejected;
- secrets and prompt-injection content are rejected or quarantined without external calls;
- repeated dry-runs are deterministic;
- repeated imports are idempotent;
- transaction failure leaves the tenant unchanged;
- rollback removes only rows created by the migration marker;
- employee A's plan cannot read or import employee B's source rows;
- temporary tasks remain in their existing SQL lifecycle;
- RAG policy citations are never derived from personal memory.

## 5. Release gate

This runbook does not authorize production migration. Production migration requires:
1. verified evidence that legacy records exist and a schema-compatible export path;
2. a reviewed dry-run plan per tenant;
3. an approved retention and deletion policy;
4. privacy approval for the legacy source and destination processing;
5. a tested backup/restore path and explicit owner approval for the production write.

Until then, keep the current local SQL memory architecture active only where the existing feature flag and privacy controls permit it.