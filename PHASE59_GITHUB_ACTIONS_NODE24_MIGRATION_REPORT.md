# Phase 59 — GitHub Actions Node 24 Runtime Migration

**Status:** Workflow updates prepared on an isolated branch; pull-request validation pending.

## Scope

Updated the repository's GitHub Actions workflows to use maintained action releases whose JavaScript runtime is Node.js 24:

- `actions/checkout@v7`
- `actions/setup-python@v7`
- `actions/setup-node@v7` (the project toolchain remains explicitly Node.js 24)
- `actions/upload-artifact@v6`
- `github/codeql-action/init@v4`, `autobuild@v4`, and `analyze@v4`
- ZAP Baseline Scan v0.15.0 and ZAP API Scan v0.10.0

The two third-party ZAP action references are pinned to the immutable commit SHAs from their signed, verified release tags. Their release metadata confirms Node.js 24 runtime support.

## Review findings fixed before PR

The initial branch migration had left three Node 20 actions behind:
- CodeQL `autobuild@v3` (init and analyze had already moved to v4).
- ZAP Baseline Scan v0.14.0.
- ZAP API Scan v0.9.0.

These have now been moved to Node 24-compatible releases. The ZAP actions are SHA-pinned.

## Compatibility notes

- The supported action releases require GitHub-hosted runner version 2.327.1 or newer for Node.js 24. The workflows use GitHub-hosted `ubuntu-latest` runners.
- The setup-node v7 change does not introduce registry authentication in these workflows: no `registry-url` input is configured.
- Python remains pinned to 3.12, and frontend toolchain Node.js remains pinned to 24.
- Existing permissions, path filters, workflow triggers, environment protections, preview-only target guards, and secret scoping are preserved.

## Validation

The standard pull-request gates must pass:
- Phase 42 product quality (backend regression, frontend tests, TypeScript/Vite build and bundle budgets).
- Dependency and static security scans.
- CodeQL Python and JavaScript/TypeScript analysis.
- Existing specialized auth, memory, and reliability workflows when their path filters apply.

The authenticated Preview workflow, live Neon integration, and OWASP ZAP Preview DAST remain manual-dispatch workflows. They are not run by this pull request, so this migration does not contact Preview/Production databases or scan a live service.

## Scope and safety

Only GitHub Actions workflow definitions and this report are in scope. No application runtime code, database schema/data, user accounts, environment variables, API credentials, privacy flags, hosting configuration, or billing plans are changed. The four memory/LLM privacy flags remain unchanged and disabled as configured.
