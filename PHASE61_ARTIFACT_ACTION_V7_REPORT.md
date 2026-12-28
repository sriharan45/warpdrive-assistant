# Phase 61 — GitHub Artifact Upload Action v7

**Status:** Upgrade prepared on a review branch; pull-request validation pending.

## Change

- Upgrade the three `actions/upload-artifact` usages in `security-scans.yml` and `zap-preview-dast.yml` from v6 to v7.
- Keep artifact names, file paths, retention periods, conditional upload behavior, and failure handling unchanged.
- Archive/ZIP behavior remains the default; no direct unarchived file upload is requested.

## Runtime and compatibility

- The v7 action executes on the Node.js 24 runtime.
- v7 adds optional direct uploads for a single file and migrates its implementation/dependencies to ESM.
- These workflows use the existing artifact archive behavior and do not set the new `archive: false` input, so the artifact contract is unchanged.

## Validation

The required product-quality, dependency/security, CodeQL, auth, memory, and reliability workflows run in the pull request. The manual Preview DAST workflow remains manual and is not dispatched by this change.

## Scope and safety

Only three workflow action references and this report are changed. No application code, databases, data, environment variables, secrets, Preview/Production targets, privacy flags, deployment settings, or billing plans are changed.
