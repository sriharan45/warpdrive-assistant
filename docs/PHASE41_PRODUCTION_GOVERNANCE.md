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
- Auto-Deploy: enabled, commit-triggered (rechecked 2026-12-18; still enabled)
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

## 2. Required Render dashboard actions

Open the [Render production service settings](https://dashboard.render.com/web/srv-dc8lb9c9v7es739i00lg).

1. [x] Set **Health Check Path** to `/health/live`; this value was read back from the Render service configuration on 2026-12-18.
2. [ ] Change **Auto-Deploy** from commit-triggered automatic deployment to **No** (manual deploy), after confirming manual deployment is available.
3. Save the Auto-Deploy change and confirm the service remains live on the expected commit.
4. For each future production release, merge only after the required GitHub checks pass, inspect the diff and Render build, then trigger the production deploy deliberately.
5. After deployment, verify `/health/live`, readiness when appropriate, login, logout, access-token refresh, page refresh/session restoration, and both Admin and Employee portal access.

**Important:** the connected Render integration used during this Phase 41 run exposes service inspection and deployment actions but does not expose an update-service-settings operation. The Health Check Path was therefore set by the operator in the dashboard and independently verified by reading the service configuration. Auto-Deploy remains enabled because the connected integration cannot update that service setting. Do not turn it off until manual production deployment access is confirmed.

## 3. Required GitHub branch protection

Open repository **Settings → Branches → Add branch protection rule** and target exactly `master`.

Recommended settings:

- Require a pull request before merging.
- Require status checks to pass before merging.
- Add the exact check context: `production-quality-gate`.
- Do not require an approving review unless a second trusted reviewer is available; this is a single-maintainer learning project.
- Block force pushes and branch deletion.
- Do not enable an administrator bypass unless there is a deliberate recovery reason.

After saving, open a harmless test PR and confirm the `production-quality-gate` check is required and reported. This repository change does not itself alter GitHub branch-protection settings. The connected GitHub integration could not access the branch-protection endpoint (HTTP 403) and exposes no branch-protection write action, so no enforcement change is claimed.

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
- [ ] Render Auto-Deploy is disabled and deliberate deploy is available.
- [ ] A controlled release has been deployed and the admin/employee authentication journeys still pass.
- [ ] Portable encrypted dumps exist for all three production databases.
- [ ] Each portable dump has been restored and validated in an isolated target.
- [ ] README deployment status accurately matches live deployment.

Do not mark Phase 41 fully complete until the dashboard settings and portable backup/restore checks above are evidenced.
