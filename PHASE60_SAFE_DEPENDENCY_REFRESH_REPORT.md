# Phase 60 — Safe Dependency Refresh

**Status:** Changes prepared on an isolated branch; pull-request validation pending.

## Updates

- `@tanstack/react-query`: 5.108.4 → 5.108.9 (patch release), including its matching `@tanstack/query-core` dependency.
- `@types/node`: 26.6.11 → 26.6.12 (patch release).
- `python-docx`: minimum supported version 1.1.0 → 1.2.0 in both `requirements.txt` and `requirements-render.txt`.

The lockfile entries were taken from the matching reviewed Dependabot updates and merged into the current lockfile; package versions and integrity hashes remain npm-generated release metadata. The requirements files retain their existing structure and encoding.

## Compatibility review

- Upstream `python-docx` 1.2.0 was released on June 16, 2025. Its release notes add comment support and state that Python 3.8 support is dropped, with testing added for Python 3.13. This project runs Python 3.12, so the project runtime remains within its supported environment. <https://github.com/python-openxml/python-docx/blob/master/HISTORY.rst>
- The React Query update preserves the same major version and React 19 peer range.
- The Node.js type package update is patch-only and does not change the runtime Node.js version.
- TypeScript 5.x and Tailwind 3.x are intentionally unchanged. Major upgrades remain separate compatibility work.

## Validation

The PR quality gates must pass:
- Full backend product-quality regression suite.
- Frontend component/workflow tests, TypeScript build, Vite production build, and bundle-size budgets.
- Full dependency/security scans and both CodeQL languages.
- Specialized authentication, tenant-memory, and reliability regressions.

## Scope and safety

Only frontend dependency manifests/lockfile and the two Python requirements files are changed. No application source, auth/session behavior, database schema or data, user accounts, environment variables, privacy flags, deployment settings, or billing plans are changed.
