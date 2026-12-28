# Phase 55 — Frontend Bundle Budget Enforcement

**Status:** Implementation on an isolated branch; awaiting the standard pull-request quality gate.

## What changed

- Vite now emits its build manifest under dist/.vite/manifest.json.
- The production build runs a repository-owned Node.js check after TypeScript and Vite compilation.
- The check requires exactly one eager JavaScript entry and caps it at 550 KiB.
- The AdminAnalyticsPage must remain a Vite dynamic entry (lazy-loaded) and is capped at 500 KiB.
- The check reads actual Vite manifest entries and filesystem sizes, rather than relying on hashed asset names or console output.

## Why

Phase 54 reduced the reported main JavaScript entry to 488.95 kB and moved the analytics route to a separate 458.73 kB chunk. This phase makes those architectural properties enforceable in the existing CI production build, so future dependency or import changes fail visibly before merge if they undo route splitting or exceed the budgets.

## Validation criteria

- Existing frontend unit/component suite remains green.
- TypeScript and production Vite build remains green.
- Bundle check reports the eager entry and deferred analytics sizes and passes both budgets.
- Existing dependency audit and Python/CodeQL gates remain green.

## Scope

No app behavior, backend, database, environment variables, privacy flags, production data, billing, or hosting tiers are changed.
