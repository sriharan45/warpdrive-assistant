# Phase 38 authenticated Preview smoke test

This workflow exercises the isolated Render Preview backend with the synthetic Preview-only Alice and Bob accounts. It verifies login, authenticated profile checks, local permanent/temporary memory CRUD, cross-employee isolation, logout, and cleanup.

## One-time GitHub setup

Create a GitHub Environment named `phase38-preview` in the repository settings.

Add exactly these two **Environment secrets** to that environment:

- `PREVIEW_ALICE_PASSWORD`
- `PREVIEW_BOB_PASSWORD`

Use the synthetic Preview-only passwords provided during the Preview environment setup. Do not add these passwords to source files, workflow YAML, repository variables, or logs. Do not reuse any Production password.

## Run the test

In GitHub, open **Actions → Phase 38 authenticated preview memory smoke → Run workflow** and select `feature/phase38-local-only-employee-memory`.

The workflow is manual-only. It does not deploy or change Render, Vercel, or Neon configuration. It connects to the isolated Preview backend at `https://warpdrive-assistant-preview.onrender.com`.

## What it checks

1. Alice and Bob can log in and their bearer-token profile matches the expected synthetic employee.
2. First authenticated memory access initializes each tenant's application-managed schema.
3. Alice can create, list, update, and delete one permanent and one temporary smoke record.
4. Bob cannot list, update, or delete Alice's memory IDs.
5. Bob can create a record in his own isolated tenant.
6. Both accounts can log out; a fresh login confirms all test records were removed.

The script uses unique per-run markers and deletes every created smoke record in a `finally` cleanup block. A GitHub Actions failure should be reviewed for any cleanup warning before rerunning.

## Scope limits

- No Production Render service, database, Vercel Production environment, or Production secret is used.
- No Gemini API key is copied into Preview. This tests local-only memory and auth, not model-generated chat responses.
- The workflow does not create or delete Neon projects and does not trigger deployments.
