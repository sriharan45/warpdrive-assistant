# Phase 41 — Production Deployment Governance

**Status:** Repository-side controls prepared in PR; Render health-check path configured and verified; Render Auto-Deploy and GitHub branch protection remain dashboard-only controls.  
**Budget:** Maintain the project's strict ₹0 recurring-cost target.

## 1. Current production baseline (audited 2026-12-18)

### Render backend

- Service: `warpdrive-assistant`
- Service ID: `srv-dc8lb9c9v7es739i00lg`
- URL: `https://warpdrive-assistant.onrender.com`
- Branch: `master`
- Current plan: Free
- Current deployed commit at audit: `a79ffcbb623c844286663e017bd62fc16cbba7e0`
- Auto-Deploy: enabled, commit-triggered; intentionally retained so passing merges to protected `master` deploy automatically
- Health Check Path: `/health/live` (saved in the Render dashboard and read back through the Render service API on 2026-12-18)
- Latest service-updated deployment after the health-check change: `dep-dcihtju1egvs73bpeeu0` — `live`, same production commit `a79ffcbb623c844286663e017bd62fc16cbba7e0`
- Application liveness endpoint: `GET /health/live`
- Readiness endpoints: `GET /health` and `GET /health/ready`

Phase 39 intentionally made `/health/live` independent of Neon and Gemini. Use this endpoint for Render's service health check so a process probe does not needlessly invoke database/provider readiness work.

### GitHub

- Default branch: `master`
- At audit, branch protection was disabled and required status checks were not configured.
- Phase 41 adds a stable workflow/job check named `production-quality-gate`.

### Neon production databases

Production consists of the control-plane database and two physically separate employee tenant databases. See [Phase 40 backup and restore verification](PHASE40_BACKUP_RESTORE_VERIFICATION.md) for snapshot IDs and isolated restore evidence.

### Vercel frontends

- Projects: `warpdrive-assistant-web` and `warpdrive-assistant-frontend` (Vite).
- Latest successful production frontend deployments observed on 2026-12-19 are from commit `4715da7832d1e5f9f95a1510cef742f91b1bc06d`.
- No custom domains are configured; the production aliases use the projects' `vercel.app` domains.
- Vercel Authentication is enabled for **Preview deployments only** on both projects (updated and read back on 2026-12-19). Production aliases are reachable without a Vercel team account; application-level Admin/Employee authentication remains responsible for access to protected routes and APIs.

## 2. Render production deployment policy

Open the [Render production service settings](https://dashboard.render.com/web/srv-dc8lb9c9v7es739i00lg).

1. [x] Health Check Path is `/health/live`; this value was read back from the Render service configuration on 2026-12-18.
2. [x] Keep **Auto-Deploy enabled** (commit-triggered). This is the deliberate project choice: approved pull-request merges to protected `master` automatically deploy the new commit.
3. For every release, create a pull request to `master`, wait for the required `production-quality-gate` check to pass, review the diff, and merge only when GitHub allows it.
4. After the automatic Render deployment, verify the deployed commit and `/health/live`; then run readiness checks as appropriate and verify login, logout, access-token refresh, page refresh/session restoration, and both Admin and Employee portal access.

The safety boundary is GitHub's active `Protect master` repository ruleset, not manual deployment. It requires pull requests and the exact `production-quality-gate` status check, blocks force pushes and deletion, and has no bypass actors. Keep Auto-Deploy ON as long as all production changes flow through this protected branch. Do not push directly to `master` or bypass the pull-request workflow.

## 3. Required GitHub branch protection

Open repository **Settings → Branches → Add branch protection rule** and target exactly `master`.

Recommended settings:

- Require a pull request before merging.
- Require status checks to pass before merging.
- Add the exact check context: `production-quality-gate`.
- Do not require an approving review unless a second trusted reviewer is available; this is a single-maintainer learning project.
- Block force pushes and branch deletion.
- Do not enable an administrator bypass unless there is a deliberate recovery reason.

Verified 2026-12-18: repository ruleset `Protect master` (ID `29901510`) is active and targets exactly `refs/heads/master`. It requires pull requests and `production-quality-gate`, blocks force pushes and deletion, and has no bypass actors. The required-status-check policy is strict (the PR branch must be up to date with `master`).

## 4. Quality-gate workflow

The workflow `.github/workflows/phase41-quality-gate.yml` runs on:

- Every pull request targeting `master`.
- Every push to `master`.
- Manual workflow dispatch.

It compiles the backend and runs:

- `tests/test_phase28_remediation.py` — authentication, CSRF, cookie refresh/session and security regressions.
- `tests/test_phase39_observability.py` — request IDs, sanitized logging, error handling and health endpoint regressions.

It uses `requirements-render.txt` plus pytest to avoid pulling the full local model/training stack into this lightweight gate. It does not contact production databases or require production secrets.

## 5. Portable encrypted database backups

Neon snapshots provide convenient provider-side recovery, but they are not a substitute for independently retained backup files.

For a portable backup:

1. Use a trusted machine with PostgreSQL client tools compatible with the database version.
2. Use an encrypted local volume (for example, BitLocker-protected storage).
3. Retrieve the connection string directly from the Neon Console. Never paste it into chat, GitHub, issue comments, shell commands committed to history, or CI configuration.
4. Set the connection string only in the current local shell session as a secret environment variable.
5. Create a custom-format dump for each of the three production databases.
6. Record only a non-secret database label, backup time (UTC), migration version, file size and SHA-256 checksum in the manifest.
7. Verify each dump by restoring it to an isolated temporary database/branch. Do not restore over a production branch during a drill.
8. Retain the dump and manifest outside the repository, CI artifacts and public cloud folders.

Example PowerShell outline (run locally; provide the value privately in the shell and do not save it in a script):

```powershell
$ErrorActionPreference = "Stop"
$backupRoot = "D:\WarpDriveEncryptedBackups"
$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd-HHmmss")
$target = Join-Path $backupRoot $stamp
New-Item -ItemType Directory -Path $target -Force | Out-Null

# Set this only in the current shell session from a private local source.
# Do not echo it, commit it, or paste it into tickets/chat.
$env:WARPDRIVE_BACKUP_DATABASE_URL = Read-Host "Paste the database URL privately"

$env:PGSSLMODE = "require"
pg_dump --format=custom --no-owner --no-acl `
  --file (Join-Path $target "database.dump") `
  --dbname $env:WARPDRIVE_BACKUP_DATABASE_URL

Get-FileHash (Join-Path $target "database.dump") -Algorithm SHA256
Remove-Item Env:WARPDRIVE_BACKUP_DATABASE_URL
Remove-Item Env:PGSSLMODE
```

Repeat separately for the control-plane database and both employee tenant databases. Ensure the destination volume is encrypted and access-controlled before storing any dump. Do not upload database dumps to GitHub or Actions artifacts.

## 6. Release acceptance checklist

- [ ] GitHub branch protection is active on `master`.
- [ ] Required `production-quality-gate` status check is enforced.
- [x] Render Health Check Path is `/health/live` (read back from Render service configuration on 2026-12-18).
- [x] Render Auto-Deploy remains enabled intentionally; production deploys are triggered by merges that pass the protected-branch rules.
- [x] Vercel Authentication protects Preview deployments only on both frontend projects; production aliases are publicly reachable (verified in project configuration on 2026-12-19).
- [ ] A controlled release has been deployed and the admin/employee authentication journeys still pass.
- [ ] Portable encrypted dumps exist for all three production databases.
- [ ] Each portable dump has been restored and validated in an isolated target.
- [ ] README deployment status accurately matches live deployment.

Do not mark Phase 41 fully complete until the portable backup/restore checks above are evidenced.
