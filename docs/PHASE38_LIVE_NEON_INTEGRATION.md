# Phase 38 live Neon sandbox integration

This is an opt-in integration test for the Phase 38 employee-local memory router. It uses only the two existing synthetic sandbox databases:

- `warpdrive-sbx-emp-alice`
- `warpdrive-sbx-emp-bob`

Do not use production employee database URLs or a production database URL.

## Configure GitHub Actions secrets

In the repository, open **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret name | Value |
|---|---|
| `PHASE38_NEON_ALICE_DATABASE_URL` | Direct PostgreSQL connection string for the Alice sandbox project, its default branch, database `neondb`, using SSL. |
| `PHASE38_NEON_BOB_DATABASE_URL` | Direct PostgreSQL connection string for the Bob sandbox project, its default branch, database `neondb`, using SSL. |
| `PHASE38_NEON_TEST_ENCRYPTION_KEY` | A random test-only string at least 32 characters long. This encrypts the two sandbox URLs in the temporary SQLite control-plane fixture; it is not a production key. |

Copy each connection string from the matching project's Neon **Connect** dialog. Keep the two URLs in separate secrets. Do not paste connection strings into pull-request comments, source files, workflow YAML, or chat.

To generate a test-only encryption key locally, run:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Save the output directly as the third GitHub secret. Do not commit it.

## Run the integration

After adding all three secrets, open the latest **Phase 38 live Neon sandbox integration** workflow run associated with PR #5 and choose **Re-run all jobs**. The workflow checks for all secrets before it opens a database connection. When secrets are missing, it skips the live test and records that no database was contacted.

The test uses the real `TenantClientManager`, tenant URI encryption/decryption, SQLAlchemy PostgreSQL connections, and `LocalTenantEmployeeMemoryService`. It validates separate database routing, permanent-memory create/search/read, cross-tenant ID denial, persistence after a router restart, and the existing tenant schema version.

## Data safety and cleanup

The test creates two random synthetic employee UUIDs and unique canary memory rows. It never uses real employee identities or personal data. A `finally` cleanup deletes only canary rows matching those random employee UUIDs and generated memory IDs. A final read verifies that no canary rows remain and that the pre-existing temporary-memory row count in each sandbox is unchanged.

The test does not create or delete Neon projects, alter production settings, invoke Gemini, or deploy to Render. A successful run validates the app's tenant routing and local-memory service against the two real sandbox PostgreSQL databases; it does not enable memory in production.
