# Phase 40 — Production Backup and Restore Verification

**Date:** 2026-12-18  
**Repository:** `sriharan45/warpdrive-assistant`  
**Purpose:** Record the manual Neon recovery points created for the two production employee tenants and the non-destructive restore drill performed against them.

## 1. Scope and safety

- No production branch was replaced.
- No application data was modified by the verification queries.
- Each restore was created as a separate, non-default branch.
- The restored branches were inspected using read-only SQL.
- The existing control-plane pre-migration snapshot was preserved.
- This report records Neon snapshots and branch restoration. It does **not** claim that portable `pg_dump` backups have been created.

## 2. Recovery points

| Database | Neon project ID | Source branch | Snapshot ID | Created (UTC) |
|---|---|---|---|---|
| Employee tenant A | `falling-recipe-02481587` | `br-round-fog-bi4snwwt` | `snap-broad-band-bi21nbrc` | 2026-12-18 11:36:44 |
| Employee tenant B | `green-unit-47441104` | `br-orange-moon-bitegts7` | `snap-withered-dawn-bim3inzh` | 2026-12-18 11:36:47 |
| Control plane | `weathered-tooth-79903569` | `br-super-meadow-bihcrc1c` | `snap-snowy-wave-bihrp786` | 2026-12-17 08:10:08 |

The control-plane snapshot predates the Phase 34 tenant migration and remains preserved as a historical recovery point. It was also restored into a separate non-default branch for a read-only recovery drill.

## 3A. Control-plane restore drill

| Item | Result |
|---|---|
| Snapshot | `snap-snowy-wave-bihrp786` |
| Restored branch | `phase40-control-plane-restore-drill-2026-12-18` |
| Restored branch ID | `br-purple-band-bizu5t89` |
| Branch state | Ready / restored |
| Default production branch | `br-super-meadow-bihcrc1c` — unchanged |
| PostgreSQL version | 18.7 |
| Alembic version in snapshot | `20261203_0005` |

Read-only inspection found 13 public base tables. It also verified the preserved pre-Phase-34 data counts:

| Table | Rows |
|---|---:|
| `users` | 4 |
| `conversations` | 7 |
| `messages` | 90 |
| `usage_events` | 46 |
| `documents` | 18 |

This confirms the central pre-migration snapshot can be restored and the preserved legacy records are present in the isolated restored branch. The current production control-plane branch was not replaced or modified.


## 3. Restore drill results

| Tenant | Restored branch | Branch ID | Neon restore status | Read-only validation |
|---|---|---|---|---|
| Employee tenant A | `phase40-restore-drill-2026-12-18` | `br-plain-sound-bipj3iv5` | Ready / restored | Passed |
| Employee tenant B | `phase40-restore-drill-2026-12-18` | `br-summer-lab-bicw1r27` | Ready / restored | Passed |

Both restored branches reported PostgreSQL 18.7 and contained the following eight public base tables:

- `tenant_conversations`
- `tenant_feedback`
- `tenant_message_citations`
- `tenant_messages`
- `tenant_permanent_memories`
- `tenant_private_conversation_notes`
- `tenant_schema_migrations`
- `tenant_temporary_memories`

Both restored branches contained all four expected migration records:

| Migration | Employee tenant A | Employee tenant B |
|---|---|---|
| `0001_tenant_initial` | Present | Present |
| `0002_tenant_private_context` | Present | Present |
| `0003_tenant_full_chat_history` | Present | Present |
| `0004_tenant_local_permanent_memory` | Present | Present |

The original `main` branches remained the default production branches after restoration.

## 4. What this proves — and what it does not

**Verified:** both tenant snapshots can be restored into isolated Neon branches; each restored branch becomes ready and contains the expected schema/migration ledger.

**Not yet verified:** restoration from portable `pg_dump` files; scheduled backups; long-term off-provider backup retention; automatic alerting for backup failures.

The temporary restore branches are retained for follow-up inspection. Remove them only after confirming the evidence is no longer needed and obtaining an explicit cleanup decision.

## 5. Operator follow-up

All three provider snapshots have now been restored into isolated branches and inspected read-only. The next backup improvement is to create one encrypted portable custom-format PostgreSQL dump for the central database and each production employee database. Store files outside Git and GitHub Actions artifacts, record SHA-256 checksums and schema versions, and verify each dump against an isolated restore target. Never write production connection strings, passwords, or dump files into the repository or CI logs.
