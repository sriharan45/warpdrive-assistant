# Phase 61 — SQL-Based Admin Analytics Aggregation

**Status:** Merged and deployed to Render production.  
**PR:** [#54](https://github.com/sriharan45/warpdrive-assistant/pull/54)  
**Merge commit:** `55e54940ef8283189baef200ab47d5c1ba1de3a7`  
**Base:** `master` at Phase 60 squash merge `f745bad97044e003188a1e31a37a559c6f4cb20a`.

## Problem

The Admin Analytics API previously selected every `UsageEvent` and every `Document` row into Python objects, then calculated daily counts, provider/model usage, and document counts in application memory. The API only returns compact aggregates, so this created unnecessary database transfer, ORM object allocation, memory use, and response latency as event history grows. The Phase 27 performance audit had already identified this as a scalability risk.

## Changes

- Moved daily request counts and average latency into a grouped SQL query; it fetches only the newest 30 days that contain usage events, then presents those buckets in ascending date order.
- Preserved UTC day bucketing on PostgreSQL and the existing SQLite test behavior.
- Moved provider/model request counts, success/no-evidence/error counts, average latency, and token totals into one grouped aggregate query.
- Replaced full document ORM loading with grouped status counts and grouped non-deleted file-type counts.
- Kept the existing Admin Analytics response schema, feedback totals, employee summary, status categories, and file-type categories unchanged.
- Added a regression test covering 36 synthetic daily events, the 30-day output boundary, all provider aggregates, document counts, and SQL query shape. The test also guards against regression to full-table ORM object materialization.

## Safety and scope

- No schema or migration changes.
- No production or Preview database data is read or modified by the tests.
- No credentials, deployment settings, privacy flags, or paid infrastructure are changed.
- The change is confined to the Admin Analytics query implementation, its regression test, and this report.

## Validation

The protected product-quality workflow executed the Phase 61 analytics regression by pytest node ID; the product-quality gate, dependency/static security scans, CodeQL (Python and JavaScript/TypeScript), and employee-memory regression workflow all passed on the synchronized PR head. The corresponding master push checks also passed. Render deployment `dep-dcp56oeq1p3s73dss1t0` for merge commit `55e54940ef8283189baef200ab47d5c1ba1de3a7` reached `live` status. The service's configured deployment health-check path is `/health/live`; no separate manual HTTP smoke result is recorded.
