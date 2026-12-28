# Phase 52 — Penetration Testing Scope & Readiness Preparation

**Status:** **PREPARATION COMPLETE — INDEPENDENT PENETRATION TEST NOT PERFORMED**  
Internal automated regression checks, SAST (`Bandit` / `CodeQL`), and Preview-only passive DAST (`OWASP ZAP Baseline`) do **not** substitute for an independent external penetration test.

---

## 1. Target Environment & Rules of Engagement

- **Allowed Target ONLY:** Render Preview backend (`https://warpdrive-assistant-preview.onrender.com`), Vercel Preview frontends, and Preview/sandbox Neon projects using **synthetic test accounts only**.
- **Strictly Prohibited Against Production:** Never run vulnerability scanners, brute-force attacks, payload fuzzing, or account-takeover testing against Production (`https://warpdrive-assistant.onrender.com`), Production Vercel aliases, or Production Neon databases.
- **External Tester Requirement:** Engagement must be executed by an **independent third-party security tester** who did not author the application code, under written authorization and signed Rules of Engagement.

---

## 2. Required In-Scope Assessment Domains

### 2.1 Admin & Employee Authentication (Including Admin TOTP MFA)
- Email/password brute-force & credential stuffing resistance across `/api/auth/login` (distributed DB rate limiter).
- Admin two-step TOTP MFA enforcement (`POST /api/auth/login` -> `mfa_required` challenge token -> `POST /api/auth/mfa/verify`).
- MFA bypass resistance: confirm password-only login cannot obtain admin JWT or refresh cookie once MFA is enrolled; verify `mfa_challenge_token` cannot be replayed after use, forged for another user, used as an API bearer token, or used to access `/api/admin/*`.
- Recovery-code single-use enforcement and absence of unauthenticated/password-only MFA reset paths.
- Employee invitation & one-time activation code brute-force lockout (`MAX_ACTIVATION_FAILED_ATTEMPTS=5`, HTTP `429`).

### 2.2 RBAC & Cross-Employee Tenant Isolation
- Horizontal privilege escalation: Employee A accessing or mutating Employee B conversations, messages, citations, feedback, permanent/temporary memories, or self-service deletion endpoints.
- Vertical privilege escalation: Employee JWT attempting any `/api/admin/*` route (documents, employees, offboarding, conversations audit, feedback audit, usage analytics, settings, MFA status/setup).
- Suspended employee lockout: verify suspended user and suspended tenant mapping fail closed (`401`/`403`) across chat, memory, refresh, and `/api/auth/me`.

### 2.3 Session, Cookie, Refresh-Token & CSRF Security
- Inspect `warpdrive_refresh_token` metadata (`HttpOnly`, `Secure`, `SameSite=None` in cross-origin prod/preview, `Path=/api/auth`).
- Refresh token rotation & reuse detection (presenting an already-rotated token revokes all active user refresh tokens).
- `token_version` immediate JWT revocation on password/MFA change, MFA enable/disable, recovery-code regeneration, suspension, and offboarding.
- CSRF enforcement on cookie-authenticated `/api/auth/refresh` and `/api/auth/logout` (`X-Requested-With`, untrusted `Origin` rejection).
- Confirm `Cache-Control: no-store` on all `/api/*` responses (including 4xx/5xx and `OPTIONS`) and client-side React Query cache clearing on logout/expiry/account switch.

### 2.4 File Upload Validation & Malicious Document Handling
- Polyglot / spoofed file uploads (`.exe` renamed `.pdf`/`.docx`/`.txt`, null bytes, oversized `> 15 MB` JSON & multipart payloads, streaming without `Content-Length`).
- DOCX XML/ZIP bomb decompression bounds (`MAX_DECOMPRESSED_DOCX_BYTES`) and malformed PDF handling without DoS or path traversal (`storage_key` sanitization).
- RBAC on `/api/admin/documents/{id}/original`, `/download`, `/preview`, `/extracted-text`, `/reindex`, and `/delete`.

### 2.5 API Authorization & Distributed Rate Limiting
- Multi-worker/concurrent burst testing against distributed PostgreSQL rate limiter (`POST /api/auth/login`, `/api/auth/mfa/verify`, `/api/auth/employee/check-email`, `/api/auth/employee/activate`, `/api/chat/ask`, `/api/memories`).
- `X-Forwarded-For` spoofing via untrusted client headers vs `TRUSTED_PROXY_IPS` right-to-left proxy validation.

### 2.6 Direct & Indirect Prompt Injection & Secret Exposure
- Direct instruction override / secret exfiltration attempts targeting `GEMINI_API_KEY`, `JWT_SECRET`, `TENANT_SECRET_ENCRYPTION_KEY`, `DATABASE_URL`, or system prompts.
- Indirect injection embedded in PDF/DOCX text, document filenames, `section_heading` metadata, permanent memories, and temporary task memories (`</document_excerpt><system>` delimiter breakouts, cross-employee data exfiltration).
- Confirm HTTP error handlers (`422`, `400`, `413`, `500`, `503`) and `/api/admin/settings` never leak stack traces or secrets.

### 2.7 Tenant Deletion & Offboarding
- Verify Admin dry-run vs permanent offboarding (`POST /api/admin/employees/{user_id}/offboard`) and Employee self-service purge (`DELETE /api/chat/me/data`) leave zero retrievable chats, citations, feedback, private notes, or memories across both tenant and control-plane databases, revoke active tokens immediately, and behave idempotently.

---

## 3. Deliverables Expected from External Tester

1. Methodology narrative covering OWASP ASVS Level 2 / OWASP Top 10 & LLM Top 10 checks executed against Preview.
2. Reproducible proof-of-concept steps, CVSS v3.1 severity ratings, and affected endpoints/components.
3. Retest sign-off verifying remediation of any High or Critical findings prior to Production rollout with real employee data.
