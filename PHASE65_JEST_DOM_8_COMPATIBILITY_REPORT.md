# Phase 65 — Testing Library jest-dom 8 Compatibility

**Status:** Test-only dependency upgrade rebased onto the Phase 64 FastAPI update; updated-base pull-request CI validation pending.

## Change

- Upgrade @testing-library/jest-dom from 6.9.1 to 8.0.0 in the frontend devDependencies.
- Synchronize the npm lockfile with the v8 package metadata, including its peer dependency ranges.
- No application runtime dependencies or production bundle source imports are changed.

## Compatibility review

- jest-dom 8 requires Node.js >=22; this project's CI/build runtime uses Node.js 24.
- jest-dom 8 declares @testing-library/dom >=10 <11; the current lockfile resolves @testing-library/dom 10.4.2.
- Its optional Vitest peer range is >=5 <6; this project uses Vitest 5.1.2.
- The update is development/test-only; Tailwind 3 and TypeScript 5 remain unchanged.

## Validation

The protected PR gates run npm ci, the complete Vitest/component test suite, TypeScript/Vite production build and bundle budgets, npm audit, CodeQL, and backend security/regression checks.

## Scope and safety

Only frontend/package.json, frontend/package-lock.json and this report are changed. No backend runtime dependencies, Production code, APIs, database, secrets, environment variables, privacy flags, hosting settings, or paid services are changed.
