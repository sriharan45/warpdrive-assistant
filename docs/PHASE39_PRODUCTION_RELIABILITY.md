# Phase 39 — Production Reliability & Observability

**Status:** Phase 39 scope and operator runbook; merge/deployment verification is tracked in PR #7.  
**Budget target:** ₹0 recurring spend; use existing Render, Neon, Vercel, and GitHub capabilities.

## 1. What changed

### Request correlation and safe diagnostics

Every HTTP request that reaches the application receives a new server-generated 32-character hexadecimal request ID in the `X-Request-ID` response header. The ID is also placed in ASGI request state as `request_id`.

The backend emits a compact JSON log for:
- unhandled request exceptions (5xx);
- 429 responses; and
- requests taking at least three seconds.

The log contains only the request ID, HTTP method, registered route template (not raw URL path segments or query string), status, duration, and exception class. Unmatched paths are logged as `<unmatched>`. This prevents one-time invitation tokens embedded in URL paths from reaching logs. It deliberately excludes request/response bodies, headers, cookies, tokens, passwords, email addresses, and exception messages. Unhandled exceptions return a generic JSON 500 response. Because the exception boundary sits inside CORS middleware, browser requests from configured origins retain CORS headers even for an unhandled 500.

### Liveness versus readiness

- `GET /health/live` is a liveness probe. It reports that the web process is running and does not connect to Neon or call Gemini.
- `GET /health` and `GET /health/ready` are readiness probes. They retain the existing provider/model and database connectivity checks.

**Render configuration recommendation:** set the Render Web Service Health Check Path to `/health/live`, not `/health` or `/health/ready`. A frequent deep-readiness probe can wake an auto-suspending Neon database and consume free compute. The current service had no health check path configured at the time of the Phase 39 audit; this repository change does not change Render service settings.

## 2. Operating the diagnostics

1. Open Render Dashboard → `warpdrive-assistant` → Logs.
2. For an application error, search for `request_exception` or `http_request`.
3. Match the JSON `request_id` with the `X-Request-ID` response header captured by the browser or caller.
4. Share only the request ID, route, HTTP status, and approximate time when reporting an issue. Never share cookies, authorization headers, request bodies, or secret environment values.

Normal successful requests are not logged by this middleware, avoiding noisy logs and unnecessary log volume. Render Free logs are not a durable audit archive; persistent authentication/admin events remain in the database audit tables where the application already records them.

## 3. Deployment controls

The Production Render service is connected to repository branch `master` and was observed with Auto-Deploy enabled. That means merging a PR to `master` starts a Production deployment automatically.

Recommended dashboard settings:
- **Auto-Deploy:** set to `No` so code can be merged and tested before an intentional Production deployment.
- **Health Check Path:** set to `/health/live` so deployment health checks do not touch Neon.

The Render service configuration must be changed in the Render dashboard; this code change does not alter those settings. Before any future Production deploy, check the PR checks, inspect the Render build and deploy events, then verify `/health/live`, the readiness endpoint when needed, and the login/session workflow.

## 4. Manual Neon backup and recovery runbook

This project uses a central Neon database plus physically separate Neon projects/databases for employee tenants. **A backup of the central database does not contain the separate employee-tenant databases.** Back up each required Neon project independently.

### Before a migration or risky data operation

1. Open the relevant Neon project in the Neon Console.
2. Use the supported snapshot/branch/restore capability available for that project and plan. Check the current plan's retention and restore limits in the Console; do not assume a fixed point-in-time retention window.
3. For an additional portable backup, use PostgreSQL client tools (`pg_dump`) from a trusted machine. Create one backup for the central database and one for every tenant database that must be recoverable.
4. Store backup files only on encrypted storage (for example, a BitLocker-protected Windows drive). Keep them outside the Git repository and never attach them to GitHub Actions artifacts or commit them.
5. Record the backup timestamp, database/project label, schema migration version, file size, and SHA-256 checksum. Do not record connection strings or passwords in the backup manifest.

Example PowerShell outline (enter connection fields locally; never paste credentials into chat or a ticket):

```powershell
$env:PGHOST = Read-Host "Neon host"
$env:PGPORT = "5432"
$env:PGDATABASE = Read-Host "Database name"
$env:PGUSER = Read-Host "Database user"
$env:PGSSLMODE = "require"
$securePassword = Read-Host "Database password" -AsSecureString
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)

try {
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    $backupDir = Read-Host "Backup folder on your encrypted drive"
    $databaseLabel = Read-Host "Safe database label (for example, central or tenant-alice)"
    $databaseLabel = $databaseLabel -replace '[^A-Za-z0-9_-]', '_'
    New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
    $timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $backupFile = Join-Path $backupDir "warpdrive-$databaseLabel-$timestamp.dump"

    pg_dump --format=custom --no-owner --no-acl --file="$backupFile"
    if ($LASTEXITCODE -ne 0) {
        Remove-Item -Force -ErrorAction SilentlyContinue $backupFile
        throw "pg_dump failed; no usable backup was produced."
    }

    Get-FileHash -Algorithm SHA256 $backupFile
    Write-Host "Backup completed: $backupFile"
}
finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:PGHOST -ErrorAction SilentlyContinue
    Remove-Item Env:PGPORT -ErrorAction SilentlyContinue
    Remove-Item Env:PGDATABASE -ErrorAction SilentlyContinue
    Remove-Item Env:PGUSER -ErrorAction SilentlyContinue
    Remove-Item Env:PGSSLMODE -ErrorAction SilentlyContinue
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
}
```

Run this separately for the central database and each tenant database. Use a PostgreSQL client version compatible with the server. Protect the resulting custom-format dump with encrypted storage; `pg_dump` output itself is not encrypted.

### Restore drill (never overwrite Production as the first test)

1. Provision a separate Neon restore branch/project or isolated database.
2. Set `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, and `PGSSLMODE=require` for that isolated target.
3. Inspect the dump with `pg_restore --list <backup-file>`.
4. With the `PG*` environment variables set for the isolated target, restore to its empty database with `pg_restore --no-owner --no-acl --dbname="$env:PGDATABASE" "$backupFile"`.
5. Verify Alembic migration version, expected table presence, row counts for representative synthetic records, document blob availability, and tenant separation.
6. Only after a successful restore drill should a separately planned recovery/cutover be considered.

Do not use `--clean` against a live database, do not run a restore against the Production connection, and do not assume a central database restore recovers tenant projects.

### Frequency and ownership

For this learning deployment, perform a manual backup before schema migrations or destructive data operations, and at a regular cadence appropriate to the value of the synthetic/demo data. No automated Production backup job is added: that would require long-lived Production database credentials in an automation environment and introduces a new secret-management and cost surface. A future backup automation phase should first define encrypted secret storage, per-tenant credential access, retention, and restore drills.

## 5. Free-tier constraints and known gaps

- No paid APM, hosted log drain, uptime monitor, or alerting service is introduced.
- Render Free logs are transient and should not be treated as the only incident record.
- The new request diagnostics are correlation aids, not durable metrics or alerting.
- Backup/export remains an operator-run task; recovery is not considered proven until a restore drill succeeds.
- No database schema, Production data, or secret environment values are changed by this phase.

## 6. Verification checklist

- [ ] `GET /health/live` returns HTTP 200 without a database check.
- [ ] `GET /health/ready` and `GET /health` retain readiness behavior.
- [ ] Each HTTP response includes `X-Request-ID`.
- [ ] An unhandled error returns a sanitized JSON 500, retains CORS for the allowed origin, and logs a matching request ID.
- [ ] Logs do not contain request bodies, cookies, authorization headers, query strings, or exception messages.
- [ ] GitHub Actions observability and existing auth/security regression tests pass.
- [ ] Render Health Check Path is configured to `/health/live`.
- [ ] Render Auto-Deploy is set to `No` if manual Production promotion is desired.
- [ ] One central and each required tenant database have a verified backup and an isolated restore drill.
