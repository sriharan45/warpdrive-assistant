# Phase 67 — TypeScript 7 Compiler Configuration Migration

**Status:** Compiler and configuration migration prepared on the current master base; required CI validation pending.

## Changes

- Upgrade the frontend TypeScript compiler from 5.9.3 to 7.1.2.
- Remove the obsolete `baseUrl` compiler option from `frontend/tsconfig.app.json`.
- Preserve the existing `@/*` path mapping as `./src/*`; TypeScript resolves `paths` relative to the tsconfig file when `baseUrl` is absent.
- Synchronize package.json and package-lock.json while retaining the already-merged Phase 65 jest-dom 8 dependency.

## Compatibility rationale

- TypeScript 7 removes `baseUrl`; the official TypeScript TSConfig reference confirms that the option is removed in 7.0 and that `paths` does not require `baseUrl` as of TypeScript 4.1.
- The existing Vite alias still resolves `@` to `frontend/src`, matching the TypeScript `@/*` mapping.
- The earlier TypeScript 7 Dependabot run passed backend regressions, frontend tests, npm audit and CodeQL; its only product-quality failure was the removed `baseUrl` option. This PR moves that fix onto current master and reruns every required check.

## Validation gate

The current-master PR must pass frontend component tests, TypeScript project build, Vite production build and bundle budget, backend product-quality checks, employee-memory regressions, npm/Python security audits, and both CodeQL language scans.

## Scope and safety

Only frontend development tooling, TypeScript configuration and this report change. Runtime app code, backend dependencies, Render requirements, APIs, databases, secrets, environment variables, privacy flags, hosting configuration and paid services remain unchanged.

## Official references

- TypeScript TSConfig reference: https://www.typescriptlang.org/tsconfig/
- TypeScript module resolution and `paths`: https://www.typescriptlang.org/docs/handbook/modules/reference.html#paths
- TypeScript 7.0 announcement: https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/
