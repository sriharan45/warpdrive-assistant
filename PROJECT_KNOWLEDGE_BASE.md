# WarpDrive Assistant (`C:\TinyLM`) — Complete Project Knowledge Base

> Permanent technical handover and maintenance reference for **WarpDrive Assistant**, an enterprise Retrieval-Augmented Generation (RAG) knowledge assistant evolved from the TinyLM BPE-512 language model workspace.
> **Target Environment:** Non-commercial personal learning & synthetic-data staging/demo (`₹0/month`: Vercel Hobby / Render Free / Neon PostgreSQL Free / Gemini Developer Free Tier).
> **Strict Secret Hygiene:** Zero credentials, connection strings, API keys, passwords, or JWT secrets appear in this document.

---

## 1. Repository Directory Tree

```text
C:\TinyLM\
├── .env                         # Runtime secrets & config (Git-ignored; NEVER commit)
├── .env.example                 # Safe placeholder-only backend env template
├── .gitignore                   # Excludes .env, .env.*, checkpoints/*, .venv/, node_modules/, dist/
├── README.md                    # Top-level project overview
├── alembic.ini                  # Alembic configuration pointing to alembic/
├── requirements.txt             # Python dependencies (FastAPI, SQLAlchemy, psycopg, PyTorch CPU, RAG)
├── PROJECT_KNOWLEDGE_BASE.md    # This handover reference document
├── PHASE_28_REMEDIATION_SUMMARY.md # Phase 28 pre-deploy fixes, test verification & next steps
├── alembic/
│   ├── env.py                   # Alembic migration runner; loads .env via load_project_dotenv()
│   ├── script.py.mako           # Template for new revisions
│   └── versions/
│       ├── 20261202_0001_phase21_auth_core.py          # users, invitations, refresh_tokens, audit_logs
│       ├── 20261202_0002_phase22_rag_documents.py      # pgvector extension, documents, document_chunks + HNSW
│       ├── 20261202_0003_phase23_rag_chat.py           # conversations, messages, message_citations, feedback, usage_events
│       ├── 20261202_0004_phase24_activation_codes.py   # activation_code_hash, failed_attempts, locked_at
│       └── 20261203_0005_phase26b_document_blobs.py    # document_blobs (PostgreSQL BYTEA / SQLite LargeBinary)
├── backend/
│   ├── __init__.py
│   ├── main.py                  # Uvicorn CLI runner (`python -m backend.main`)
│   ├── app.py                   # FastAPI factory (`create_app`), CORS, RequestSizeLimitMiddleware, error handlers
│   ├── config.py                # `BackendSettings`, `load_project_dotenv`, `load_backend_settings`
│   ├── lifespan.py              # Startup/shutdown orchestration (DB -> Storage -> Embedder -> TinyLM -> LLM)
│   ├── database.py              # `normalize_database_url`, `create_db_engine`, `session_scope`, `get_db_session`
│   ├── models.py                # SQLAlchemy 2.x ORM models (`12` app tables + `EmbeddingVector` TypeDecorator)
│   ├── security.py              # Argon2id, HS256 JWT, SHA-256 tokens/codes, rate limiters, audit sanitizer
│   ├── bootstrap_admin.py       # CLI to create the single initial Admin account once
│   ├── auth_dependencies.py     # `get_current_user` & `require_admin` FastAPI dependencies
│   ├── auth_routes.py           # `/api/auth/*` login, refresh, logout, invitations, employee activation
│   ├── auth_schemas.py          # Auth/Employee Pydantic v2 request/response models
│   ├── email_service.py         # Pluggable `InvitationDeliveryProvider` + dev stub
│   ├── document_routes.py       # `/api/admin/documents/*` upload, list, detail, status, reindex, delete
│   ├── document_schemas.py      # Document Pydantic v2 schemas
│   ├── storage.py               # `DocumentStorageProvider`, `LocalDocumentStorage`, `CloudflareR2Storage`, `NeonDocumentStorage`
│   ├── ingestion.py             # PDF (PyMuPDF/pypdf), DOCX (python-docx), TXT extraction & chunking
│   ├── embeddings.py            # `EmbeddingProvider`, `GeminiEmbeddingProvider`, `DeterministicHashEmbeddingProvider`
│   ├── retrieval.py             # `VectorRetriever` (`pgvector` cosine distance `<=>` & SQLite fallback)
│   ├── rag_context.py           # XML-escaped prompt context assembly, dedup, truncation, citations
│   ├── rag_answer.py            # `RAG_SYSTEM_PROMPT`, no-evidence guard, `run_rag_answer_pipeline`
│   ├── llm_provider.py          # `ModelProvider`, `GeminiProvider`, `TinyLMProvider`
│   ├── chat_routes.py           # `/api/chat/*` ask, conversations, citations, feedback
│   ├── chat_schemas.py          # Chat/Citation/Feedback/Usage Pydantic v2 schemas
│   ├── admin_employee_routes.py # `/api/admin/employees/*` list, approve w/ code, revoke, suspend, reactivate
│   ├── admin_chat_routes.py     # `/api/admin/{conversations,feedback,usage}` inspection endpoints
│   ├── admin_analytics_routes.py# `/api/admin/{overview,analytics,settings}` dashboards & safe settings
│   ├── routes.py                # Legacy Phase 18 routes: `/health`, `/api/model/status`, `/api/generate`
│   └── schemas.py               # Phase 18 generation/health schemas & `ErrorResponse`
├── frontend/
│   ├── .env.example             # `VITE_API_BASE_URL` placeholder
│   ├── vercel.json                # SPA fallback rewrite + CSP/X-Frame-Options/nosniff/Referrer/Permissions headers
│   ├── index.html               # HTML root mounting `/src/main.tsx`
│   ├── package.json             # React 19, Vite, React Router 7, Tailwind CSS, Zod (>=4.6.6), Recharts, Vitest
│   ├── package-lock.json
│   ├── postcss.config.js & tailwind.config.ts
│   ├── tsconfig.json, tsconfig.app.json, tsconfig.node.json
│   ├── vite.config.ts           # Dev server `/api` & `/health` proxy -> `127.0.0.1:8000`, Vitest config
│   └── src/
│       ├── main.tsx & App.tsx   # React root + `BrowserRouter` routes (`AppRoutes`)
│       ├── app/                 # `AuthContext.tsx`, `ThemeContext.tsx`
│       ├── components/          # `BrandMark`, `ProtectedRoute`, `StateFeedback`, `ThemeToggle`, `ui.tsx`
│       ├── features/chat/       # `CitationModal.tsx`
│       ├── layouts/             # `AdminLayout.tsx`
│       ├── pages/               # Landing, AdminLogin, EmployeeLogin, EmployeeChat, + 7 `admin/` pages
│       ├── services/            # `apiClient.ts`, `authService.ts`, `adminService.ts`, `chatService.ts`
│       ├── styles/globals.css   # Tailwind theme tokens
│       ├── types/api.ts         # TypeScript API interfaces
│       ├── utils/               # `cn.ts`, `format.ts`
│       └── test/                # `setup.ts`, `App.test.tsx` (Vitest UI tests)
├── checkpoints/                 # Pretrained TinyLM `.pt` weights (Git-ignored; DO NOT modify/retrain)
├── configs/                     # JSON configs (`backend.json`, `training*.json`, `bpe_512.json`, `baseline.json`)
├── data/                        # Dataset artifacts + local dev `document_store/` (Git-ignored uploads)
├── model/, generation/, tokenizer/, training/  # Original TinyLM BPE-512 transformer & inference engine
├── tests/                       # 16 unittest files (`test_phase21..26b`, `test_phase28_remediation`, `test_backend`, model/tokenizer tests)
└── experiments/                 # Phase 3–27 technical reports, audits, and training logs
```

---

## 2. File-by-File Inventory & Impact Map

### 2.1 Root, Configuration & Migrations

| File Path | Category | Purpose & Key Symbols | Dependents | Change Impact |
|---|---|---|---|---|
| `backend/config.py` | Configuration | `BackendSettings`, `DefaultGenerationSettings`, `load_project_dotenv()`, `load_backend_settings()` | `app.py`, `lifespan.py`, `alembic/env.py`, all route modules | **Critical** — validates all startup settings; breaking names/defaults affects API startup & tests. |
| `backend/database.py` | Infrastructure / Config | `normalize_database_url()`, `create_db_engine()` (`QueuePool`, `pool_pre_ping`, `pool_recycle=300`), `create_session_factory()`, `check_db_health()`, `get_db_session()`, `session_scope()` | `lifespan.py`, `bootstrap_admin.py`, all DB routes | **High** — pool/driver changes affect every DB query across Neon & SQLite tests. |
| `alembic/env.py` | Migration Runner | Runs `_resolve_sqlalchemy_url()` with `load_project_dotenv()` and `Base.metadata` | Alembic CLI & migration unit tests | **Medium** — must stay aligned with `models.py` and `config.py`. |
| `alembic/versions/20261202_0001..20261203_0005` | Migrations | Schema evolution chain (`0001`..`0005`) | Neon & test DB schemas | **Critical** — never edit historical applied revisions; add new revisions forward. |
| `configs/backend.json` | Configuration | Default host, port, TinyLM checkpoint paths, CORS origins, generation defaults | `config.py` | **Low** — overridden by env vars. |
| `.env.example` / `frontend/.env.example` | Config Templates | Placeholder-only environment templates | Developer setup | **Low** — must never hold real credentials. |
| `requirements.txt` | Dependencies | Python packages (`fastapi`, `sqlalchemy`, `psycopg[binary]`, `pgvector`, `pymupdf`, `python-docx`, `torch==2.15.0+cpu`, `argon2-cffi`, `PyJWT`) | Virtual environment & Render build | **High** — mixing training deps increases container RAM/build time. |

### 2.2 Backend Core, Auth & Routes

| File Path | Category | Purpose & Key Symbols | Dependents | Change Impact |
|---|---|---|---|---|
| `backend/app.py` | API Core | `create_app()`, `RequestSizeLimitMiddleware` (`16 KB` JSON vs `15 MB + 64 KB` upload), `CORSMiddleware`, error handlers | `main.py`, all tests, ASGI servers | **Critical** — middleware order ensures CORS headers on errors; changes affect all HTTP traffic. |
| `backend/lifespan.py` | Runtime Lifecycle | `create_lifespan()`, `RequestCapacityGuard`; initializes DB -> DocumentStorage -> EmbeddingProvider -> TinyLMInference -> LLMProvider cleanly | `app.py` | **Critical** — DB must initialize before `NeonDocumentStorage`; resource disposal on shutdown. |
| `backend/models.py` | Data Model | `Base`, `EmbeddingVector`, `User`, `Invitation`, `RefreshToken`, `AuditLog`, `Document`, `DocumentChunk`, `DocumentBlob`, `Conversation`, `Message`, `MessageCitation`, `Feedback`, `UsageEvent` | Alembic, all backend routes & services | **Critical** — ORM changes require matching Alembic migration and schema verification. |
| `backend/security.py` | Security Utility | Argon2id `hash_password`/`verify_password`, `create_access_token`/`decode_access_token` (`HS256`), `extract_client_ip` (trusted-proxy aware), `generate_activation_code`/`hash_activation_code`, `LoginRateLimiter`, `SlidingWindowRateLimiter`, `sanitize_audit_metadata` | `auth_routes.py`, `auth_dependencies.py`, `admin_employee_routes.py`, `chat_routes.py` | **Critical** — changes impact password policy, client IP attribution, and brute-force guards. |
| `backend/auth_dependencies.py` | Security / API | `_bearer_scheme`, `get_current_user` (checks DB `is_active` & `token_version`), `require_admin` | Protected `/api/chat/*` & `/api/admin/*` routers | **Critical** — RBAC enforcement boundary. |
| `backend/auth_routes.py` | API / Auth | `/api/auth/*`: `login`, `refresh_tokens`, `logout`, `get_me`, invitation & `employee_check_email`/`employee_activate`, `_validate_refresh_logout_csrf`, `_set_refresh_cookie` | Frontend auth flow | **Critical** — cookie attributes, CSRF validation, token rotation, and lockout logic. |
| `backend/bootstrap_admin.py` | Admin CLI Utility | `bootstrap_initial_admin()` (`python -m backend.bootstrap_admin`); creates initial active admin strictly when `0` admins exist | Initial DB setup | **Low** — standalone CLI. |
| `backend/email_service.py` | Utility | `InvitationDeliveryProvider` protocol & `DevelopmentInvitationDelivery` | `lifespan.py`, `auth_routes.py` | **Low** — legacy token-invite stub (v1 uses Admin-revealed activation codes). |
| `backend/admin_employee_routes.py` | API / Admin | `/api/admin/employees/*`: `list_employees`, `approve_employee`, `revoke_employee_activation`, `suspend_employee`, `reactivate_employee` | Admin Employees UI | **High** — `suspend_employee` bumps `token_version` and revokes refresh tokens immediately. |
| `backend/document_routes.py` | API / Admin | `/api/admin/documents/*`: `upload_document`, `list_documents`, `get_document`, `get_document_status`, `reindex_document`, `delete_document` | Admin Documents UI | **Critical** — orchestrates storage + extraction + chunking + embedding + blob cleanup. |
| `backend/storage.py` | Business Logic / Infra | `validate_upload_file`, `build_safe_storage_key`, `LocalDocumentStorage`, `CloudflareR2Storage`, `NeonDocumentStorage` (`BYTEA`, semaphore=2, SHA-256 check, `select(1)` `exists`) | `lifespan.py`, `document_routes.py` | **Critical** — binary durability and upload security guards. |
| `backend/ingestion.py` | Business Logic | `extract_pdf_pages`, `extract_docx_pages`, `extract_txt_pages`, `chunk_extracted_pages` | `document_routes.py` | **Medium** — determines chunk quality, page/heading metadata, and token counts. |
| `backend/embeddings.py` | AI Integration | `GeminiEmbeddingProvider` (`gemini-embedding-001`, 768 dims), `DeterministicHashEmbeddingProvider` (tests only), `l2_normalize` | `lifespan.py`, `document_routes.py`, `retrieval.py` | **Critical** — changing embedding model/dim invalidates stored `document_chunks` vectors until re-indexed. |
| `backend/retrieval.py` | Business Logic | `VectorRetriever.retrieve()` using PostgreSQL `Vector.cosine_distance()` (`<=>`) or Python cosine fallback for SQLite | `rag_answer.py` | **High** — controls top-k candidate retrieval & filters deleted/failed docs. |
| `backend/rag_context.py` | Business Logic | `build_rag_context()`, `_escape_untrusted_xml()`, dedup, truncation, `CitationItem` generation | `rag_answer.py` | **High** — enforces untrusted document delimiters & char caps. |
| `backend/rag_answer.py` | Business Logic | `RAG_SYSTEM_PROMPT`, `NO_EVIDENCE_RESPONSE`, `run_rag_answer_pipeline()` | `chat_routes.py` | **Critical** — orchestrates retrieval + no-evidence guard + LLM prompt/response. |
| `backend/llm_provider.py` | AI Integration | `ModelProvider`, `GeminiProvider` (`gemini-3.5-flash-lite`), `TinyLMProvider`, `create_llm_provider()` | `lifespan.py`, `chat_routes.py`, `rag_answer.py` | **Critical** — external LLM HTTP transport, error translation, token telemetry. |
| `backend/chat_routes.py` | API / Employee | `/api/chat/*`: `ask_question`, conversations CRUD (soft-delete), feedback submit, message citations | Employee Chat UI | **High** — enforces strict `employee_id == current_user.id` data isolation. |
| `backend/admin_chat_routes.py` | API / Admin | `/api/admin/{conversations,feedback,usage}` audit views including soft-deleted employee chats | Admin Conversations & Feedback UI | **Medium** — read-only admin governance APIs. |
| `backend/admin_analytics_routes.py` | API / Admin | `/api/admin/{overview,analytics,settings}` counts, Recharts time series, non-secret config summary | Admin Overview, Analytics, Settings UI | **Medium** — `get_admin_settings` must never expose secret env vars. |
| `backend/routes.py` & `schemas.py` | Legacy API | Phase 18 routes: `/health`, `/api/model/status`, `/api/generate` | Render/health monitors, `test_backend.py` | **Medium** — `/health` readiness governs uptime checks. |

### 2.3 Frontend (`frontend/src/`)

| File/Directory | Category | Purpose | Key Symbols / Components |
|---|---|---|---|
| `src/App.tsx`, `main.tsx` | UI Routing | React Query client, providers, `<Routes>` with `ProtectedRoute` | `AppRoutes`, `App` |
| `src/app/AuthContext.tsx` | State | Restores session on load via `/api/auth/refresh` + `/api/auth/me`, manages `logout` | `AuthProvider`, `useAuth` |
| `src/app/ThemeContext.tsx` | State | Dark/light toggle persisted in `localStorage` (`warpdrive_ui_theme` only) | `ThemeProvider`, `useTheme` |
| `src/services/apiClient.ts` | API Client | Holds short-lived JWT strictly in JS memory (`inMemoryAccessToken`), auto-refreshes once on `401`, friendly error mapper (`503/504/429`) | `apiRequest`, `refreshAccessToken`, `ApiError` |
| `src/services/{auth,admin,chat}Service.ts` | Services | Typed wrappers over FastAPI auth, admin, and chat endpoints | `authService`, `adminService`, `chatService` |
| `src/pages/LandingPage.tsx` | Public UI | Marketing/entry page linking to Admin & Employee sign-in | `LandingPage` |
| `src/pages/AdminLoginPage.tsx` | Auth UI | Admin email/password login form -> `/admin/overview` | `AdminLoginPage` |
| `src/pages/EmployeeLoginPage.tsx` | Auth UI | Step 1 check-email -> conditional Password login OR Activation Code setup | `EmployeeLoginPage` |
| `src/pages/EmployeeChatPage.tsx` | Employee UI | Responsive conversation sidebar, grounded AI chat, citation badges, feedback buttons, rename/delete | `EmployeeChatPage` |
| `src/features/chat/CitationModal.tsx` | UI Component | Modal showing document title, filename, page number, score, excerpt | `CitationModal` |
| `src/layouts/AdminLayout.tsx` | Admin Shell | Sidebar navigation across 7 admin panels + responsive drawer | `AdminLayout` |
| `src/pages/admin/*` | Admin UI | `AdminOverviewPage`, `AdminDocumentsPage` (upload/reindex/delete/replace), `AdminEmployeesPage` (approve/copy code/suspend/reactivate), `AdminConversationsPage`, `AdminFeedbackPage`, `AdminAnalyticsPage` (Recharts), `AdminSettingsPage` | 7 modular page components |

### 2.4 TinyLM Heritage & Test Suite

- **`model/`, `generation/`, `tokenizer/`, `training/`**: Pretrained BPE-512 TinyLM causal transformer (`940,800` params, `vocab_size=512`, `context_length=128`, `checkpoints/bpe_512/best.pt`). Preserved untouched; powers legacy `/api/generate` and offline `TinyLMProvider` comparisons.
- **`tests/`**: `16` `unittest` modules (`189` total tests covering Phases 1–28: `test_model`, `test_tokenizer`, `test_bpe_tokenizer`, `test_bpe_integration`, `test_dataset_expanded`, `test_training`, `test_generation`, `test_inference_engine`, `test_backend`, `test_phase21_auth_and_db`, `test_phase22_documents_and_rag`, `test_phase23_rag_chat`, `test_phase24_backend_apis`, `test_phase25_full_integration`, `test_phase26b_neon_storage`, `test_phase28_remediation`).

---

## 3. Application Architecture & Workflows

### 3.1 System Architecture Diagram

```mermaid
flowchart LR
    U["Employee / Admin Browser"] -->|"HTTPS SPA + Fetch (Bearer JWT + HttpOnly Cookie)"| FE["React SPA (Vite / Vercel)"]
    FE -->|"REST API (/api/*)"| MW["FastAPI Middleware (CORS + Size Limit)"]
    MW --> AUTH["Auth & RBAC (Argon2id + HS256 JWT + Refresh Rotation)"]
    MW --> DOCAPI["Admin Document API (/api/admin/documents)"]
    MW --> CHATAPI["Employee Chat & Admin Review APIs"]

    DOCAPI -->|"1. Extract PDF/DOCX/TXT + Chunk"| ING["Ingestion & Chunking"]
    DOCAPI -->|"2. Store Raw Binary (<=15MB)"| BLOB[("Neon Postgres: document_blobs BYTEA")]
    ING -->|"3. Embed Chunks (768-dim)"| GEMEMB["Gemini API: gemini-embedding-001"]
    GEMEMB -->|"4. Store Vectors"| VEC[("Neon Postgres: pgvector HNSW")]

    CHATAPI -->|"5. Embed Question"| GEMEMB
    CHATAPI -->|"6. Cosine Search (<=>)"| VEC
    VEC -->|"7. Top-K Excerpts"| CTX["RAG Context Builder (XML-Escaped)"]
    CTX -->|"8. Grounded Prompt"| GEMLLM["Gemini API: gemini-3.5-flash-lite"]
    GEMLLM -->|"9. Answer + Telemetry"| CHATAPI
    CHATAPI -->|"10. Persist Messages, Citations, UsageEvent"| DB[("Neon Postgres Core Tables")]
    CHATAPI -->|"11. Cited Answer"| FE
```

### 3.2 End-to-End Request & Workflow Breakdown

1. **Employee Chat & RAG Request Flow (`/api/chat/ask`)**:
   - Browser attaches `Authorization: Bearer <access_token>` from JS memory (`apiClient.ts`).
   - `get_current_user` verifies HS256 JWT signature, expiry (`15 min`), `User.is_active == True`, and `User.token_version == jwt.ver`.
   - `SlidingWindowRateLimiter` checks `20` req / `60s` per user; `body.question` validated (`<= 2000` chars).
   - `VectorRetriever` calls `GeminiEmbeddingProvider.embed_query()` (`gemini-embedding-001`, 768 dims, `RETRIEVAL_QUERY`) and runs PostgreSQL `cosine_distance` (`<=>`) against `document_chunks` joined to `documents.status == 'indexed'`.
   - `build_rag_context()` deduplicates chunk text by SHA-256, wraps up to `max_chunks=5` excerpts inside HTML-escaped `<document_excerpt>` tags within `max_context_chars=3000`.
   - If zero chunks qualify (`built.has_evidence == False`), returns `NO_EVIDENCE_RESPONSE` immediately with `0` LLM tokens (`usage_status='no_evidence'`).
   - Otherwise calls `GeminiProvider.generate_answer()` (`gemini-3.5-flash-lite`, `RAG_SYSTEM_PROMPT`, last 6 conversation turns).
   - Persists `Message` (user + assistant), immutable `MessageCitation` snapshots, and `UsageEvent` (tokens, latency, status) and returns `ChatAskResponse`.
2. **Authentication & Refresh Token Rotation (`/api/auth/*`)**:
   - Login checks Argon2id password hash + per-(`IP|email`) `LoginRateLimiter` (`5` attempts / `300s`).
   - Issues short-lived HS256 JWT in JSON + sets random `warpdrive_refresh_token` in an `HttpOnly` cookie scoped to `path=/api/auth` (`SameSite=Lax` when `COOKIE_SECURE=false`; `SameSite=None; Secure` when `COOKIE_SECURE=true`), storing only its SHA-256 hash in `refresh_tokens`.
   - Refresh creates a new `RefreshToken`, marks old token `revoked_at` & `replaced_by_token_id`, and issues a fresh access JWT. Presenting an already-rotated/revoked token triggers replay protection (`auth.refresh_reuse_detected`), revoking ALL active refresh tokens for that user.
3. **Employee Approval & Activation Flow**:
   - No public self-registration exists. Admin calls `POST /api/admin/employees/approve` -> generates `WD-XXXX-XXXX` code, stores `SHA256(email|code)` in `invitations`, shows plaintext code ONCE.
   - Employee enters email on `/login/employee` (`POST /api/auth/employee/check-email`) -> `pending_activation` -> enters code, full name, and >=10-char password (`POST /api/auth/employee/activate`). `5` failed attempts lock the invitation (`locked_at`).
4. **Document Upload, Storage (`NeonDocumentStorage`), Re-Index & Deletion**:
   - `validate_upload_file` checks `.pdf`/`.docx`/`.txt`, `<= 15 MB`, binary headers (`%PDF-`, DOCX ZIP structure + `50 MB` zip-bomb cap, UTF-8/CP1252 text), and computes SHA-256 checksum.
   - Duplicate active checksums return `409` unless `replace_existing=true`.
   - `NeonDocumentStorage.put_bytes` (bounded by `BoundedSemaphore(2)`) stores original bytes in `document_blobs.content_bytes` (`BYTEA`), followed by text extraction, chunking, `gemini-embedding-001` batch embedding (`RETRIEVAL_DOCUMENT`), atomic DB commit, and `link_document()`.
   - Re-index (`POST /api/admin/documents/{id}/reindex`) reloads raw bytes via `get_bytes` (verifying SHA-256 integrity via `hmac.compare_digest`) and atomically replaces `document_chunks`.
   - Permanent delete (`DELETE /api/admin/documents/{id}`) removes `document_chunks`, deletes `document_blobs` in the same DB transaction (`neon_db`), sets `documents.status = 'deleted'`, and leaves historical `MessageCitation` snapshots intact.
5. **Admin Analytics, Audit & Soft-Delete Governance**:
   - Employee conversation deletion sets `conversations.deleted_at` (hiding from `/api/chat/*`), while `/api/admin/conversations` continues surfacing records for compliance audit.
   - `/api/admin/overview` and `/api/admin/analytics` compute real counts, daily question charts, feedback ratios, document status counts, and Gemini token/latency rollups.

---

## 4. Complete API Reference

| Method | Path | Purpose | Auth | Role | Key Request Fields / Params | Response Summary | Source File |
|---|---|---|---|---|---|---|---|
| `GET` | `/health` | Readiness & DB/engine health check | No | Public | — | `200`/`503` `{status, model_loaded, ready, detail}` | `backend/routes.py` |
| `GET` | `/api/model/status` | Legacy TinyLM BPE-512 metadata | No | Public | — | Model vocab/step/params (no paths) | `backend/routes.py` |
| `POST` | `/api/generate` | Legacy CPU TinyLM text generation | No *(harden in prod)* | Public | `{prompt, max_new_tokens, temperature, top_k, top_p, greedy, seed}` | `GenerateResponse` or `429`/`503` | `backend/routes.py` |
| `POST` | `/api/auth/login` | User login + JWT + refresh cookie | No | Any active user | `{email, password}` | `LoginResponse` + `Set-Cookie` | `backend/auth_routes.py` |
| `POST` | `/api/auth/refresh` | Rotate refresh token -> new access JWT | Refresh token/cookie | Active user | `{refresh_token?}` or cookie | `RefreshResponse` + `Set-Cookie` | `backend/auth_routes.py` |
| `POST` | `/api/auth/logout` | Revoke refresh token & clear cookie | Optional token/cookie | Any | `{refresh_token?}` or cookie | `{logged_out: true}` | `backend/auth_routes.py` |
| `GET` | `/api/auth/me` | Current user profile | Bearer JWT | Any active | — | `UserSummary` | `backend/auth_routes.py` |
| `POST` | `/api/auth/employee/check-email` | Check employee onboarding status | No (rate-limited) | Public | `{email}` | `{email, status, expires_at?}` | `backend/auth_routes.py` |
| `POST` | `/api/auth/employee/activate` | Activate approved employee via `WD-...` code | No (rate-limited + locked) | Approved email | `{email, activation_code, full_name, password}` | `LoginResponse` + `Set-Cookie` | `backend/auth_routes.py` |
| `POST` | `/api/auth/invitations` | Legacy email-link invitation create | Bearer JWT | Admin | `{email}` | `{invitation, invitation_url}` | `backend/auth_routes.py` |
| `POST` | `/api/auth/invitations/{invitation_id}/revoke` | Revoke pending link invitation | Bearer JWT | Admin | `invitation_id` (UUID) | `InvitationSummary` | `backend/auth_routes.py` |
| `GET` | `/api/auth/invitations/validate` | Validate legacy invite token | No | Public | `?token=...` | `{valid, email, expires_at}` | `backend/auth_routes.py` |
| `POST` | `/api/auth/invitations/accept` | Accept legacy invite token | No | Invited email | `{token, full_name, password}` | `{activated, user}` | `backend/auth_routes.py` |
| `GET` | `/api/admin/employees` | List employees + invitation states | Bearer JWT | Admin | `?status, ?search, ?limit, ?offset` | `{items, total}` | `backend/admin_employee_routes.py` |
| `POST` | `/api/admin/employees/approve` | Approve email & return one-time code | Bearer JWT | Admin | `{email}` | `{employee, activation_code, expires_at, notice}` | `backend/admin_employee_routes.py` |
| `POST` | `/api/admin/employees/invitations/{invitation_id}/revoke` | Revoke pending activation code | Bearer JWT | Admin | `invitation_id` (UUID) | `AdminEmployeeRecord` | `backend/admin_employee_routes.py` |
| `POST` | `/api/admin/employees/{user_id}/suspend` | Deactivate employee & kill sessions | Bearer JWT | Admin | `user_id` (UUID) | `AdminEmployeeRecord` | `backend/admin_employee_routes.py` |
| `POST` | `/api/admin/employees/{user_id}/reactivate` | Reactivate suspended employee | Bearer JWT | Admin | `user_id` (UUID) | `AdminEmployeeRecord` | `backend/admin_employee_routes.py` |
| `POST` | `/api/admin/documents/upload` | Upload PDF/DOCX/TXT, store, chunk, embed | Bearer JWT | Admin | Multipart `file`, `title?`, `replace_existing?` | `DocumentSummary` (`201`) | `backend/document_routes.py` |
| `GET` | `/api/admin/documents` | List documents with filters | Bearer JWT | Admin | `?status, ?file_type, ?include_deleted, ?search, ?limit, ?offset` | `DocumentListResponse` | `backend/document_routes.py` |
| `GET` | `/api/admin/documents/{document_id}` | Get document metadata | Bearer JWT | Admin | `document_id` (UUID) | `DocumentSummary` | `backend/document_routes.py` |
| `GET` | `/api/admin/documents/{document_id}/status` | Lightweight document status check | Bearer JWT | Admin | `document_id` (UUID) | `DocumentStatusResponse` | `backend/document_routes.py` |
| `POST` | `/api/admin/documents/{document_id}/reindex` | Re-extract/re-embed from stored blob | Bearer JWT | Admin | `document_id` (UUID) | `DocumentSummary` | `backend/document_routes.py` |
| `DELETE` | `/api/admin/documents/{document_id}` | Delete chunks + blob; mark `deleted` | Bearer JWT | Admin | `document_id` (UUID) | `DocumentDeleteResponse` | `backend/document_routes.py` |
| `GET` | `/api/admin/conversations` | Audit all employee conversations | Bearer JWT | Admin | `?employee_id, ?search, ?date_from, ?date_to, ?include_deleted, ?limit, ?offset` | `AdminConversationListResponse` | `backend/admin_chat_routes.py` |
| `GET` | `/api/admin/conversations/{conversation_id}` | Full conversation + citations + feedback | Bearer JWT | Admin | `conversation_id` (UUID) | `AdminConversationDetailResponse` | `backend/admin_chat_routes.py` |
| `GET` | `/api/admin/feedback` | List employee answer feedback | Bearer JWT | Admin | `?rating, ?employee_id, ?date_from, ?date_to, ?limit, ?offset` | `AdminFeedbackListResponse` | `backend/admin_chat_routes.py` |
| `GET` | `/api/admin/usage` | Token & latency telemetry breakdown | Bearer JWT | Admin | `?employee_id, ?provider, ?status, ?date_from, ?date_to, ?limit, ?offset` | `AdminUsageResponse` | `backend/admin_chat_routes.py` |
| `GET` | `/api/admin/overview` | Dashboard KPIs + recent 12 audit events | Bearer JWT | Admin | — | `AdminOverviewResponse` | `backend/admin_analytics_routes.py` |
| `GET` | `/api/admin/analytics` | Daily questions, feedback, docs, providers | Bearer JWT | Admin | — | `AdminAnalyticsResponse` | `backend/admin_analytics_routes.py` |
| `GET` | `/api/admin/settings` | Sanitized non-secret runtime settings | Bearer JWT | Admin | — | `AdminSafeSettingsResponse` | `backend/admin_analytics_routes.py` |
| `POST` | `/api/chat/ask` | Grounded RAG question & answer turn | Bearer JWT | Any active | `{question, conversation_id?}` | `ChatAskResponse` | `backend/chat_routes.py` |
| `GET` | `/api/chat/conversations` | List caller's active conversations | Bearer JWT | Any active | `?limit, ?offset` | `ConversationListResponse` | `backend/chat_routes.py` |
| `GET` | `/api/chat/conversations/{conversation_id}` | Caller's conversation messages | Bearer JWT | Owner | `conversation_id` (UUID) | `ConversationDetailResponse` | `backend/chat_routes.py` |
| `PATCH` | `/api/chat/conversations/{conversation_id}` | Rename caller's conversation | Bearer JWT | Owner | `{title}` | `ConversationSummary` | `backend/chat_routes.py` |
| `DELETE` | `/api/chat/conversations/{conversation_id}` | Soft-delete from caller's view | Bearer JWT | Owner | `conversation_id` (UUID) | `ConversationDeleteResponse` | `backend/chat_routes.py` |
| `POST` | `/api/chat/messages/{message_id}/feedback` | Submit 1 helpful/unhelpful rating | Bearer JWT | Owner | `{rating, reason?}` | `FeedbackOut` (`201`) | `backend/chat_routes.py` |
| `GET` | `/api/chat/messages/{message_id}/citations` | Read citations for owned message | Bearer JWT | Owner | `message_id` (UUID) | `MessageCitationsResponse` | `backend/chat_routes.py` |

---

## 5. Complete Database Reference (Neon PostgreSQL 18.7 + `pgvector 0.8.7`)

### 5.1 Alembic Revision Chain

| Revision | Parent | Summary |
|---|---|---|
| `20261202_0001` | `<base>` | Creates `users`, `invitations`, `refresh_tokens`, `audit_logs` |
| `20261202_0002` | `20261202_0001` | Runs `CREATE EXTENSION IF NOT EXISTS vector`; creates `documents`, `document_chunks` (`vector(768)` + `ix_document_chunks_embedding_hnsw USING hnsw (embedding vector_cosine_ops)`) |
| `20261202_0003` | `20261202_0002` | Creates `conversations`, `messages`, `message_citations`, `feedback`, `usage_events` |
| `20261202_0004` | `20261202_0003` | Adds `activation_code_hash`, `failed_attempts`, `locked_at` to `invitations` |
| `20261203_0005` (`head`) | `20261202_0004` | Creates isolated `document_blobs` (`BYTEA` on Postgres, `LargeBinary` on SQLite) |

### 5.2 Tables, Columns, Keys & Constraints (`backend/models.py`)

1. **`users`**: `id` (UUID PK), `email` (`VARCHAR(320)` unique, indexed), `password_hash` (`VARCHAR(512)`), `full_name` (`VARCHAR(200)`), `role` (`CHECK role IN ('admin','employee')`), `is_active` (bool), `token_version` (int, incremented on suspension), `created_at`, `updated_at`, `last_login_at`. Index: `(role, is_active)`.
2. **`invitations`**: `id` (UUID PK), `email`, `token_hash` (unique `CHAR(64)`), `activation_code_hash` (indexed), `failed_attempts` (`int`), `locked_at`, `invited_by` (`FK users.id ON DELETE RESTRICT`), `expires_at`, `accepted_at`, `revoked_at`, `created_at`. Partial unique index `uq_invitations_pending_email` on `(email) WHERE accepted_at IS NULL AND revoked_at IS NULL`.
3. **`refresh_tokens`**: `id` (UUID PK), `user_id` (`FK users.id ON DELETE CASCADE`), `token_hash` (unique `VARCHAR(64)`), `expires_at`, `revoked_at`, `created_at`, `replaced_by_token_id` (`FK refresh_tokens.id ON DELETE SET NULL`).
4. **`audit_logs`**: `id` (UUID PK), `actor_user_id` (`FK users.id ON DELETE SET NULL`), `action` (`VARCHAR(100)`), `target_type`, `target_id`, `created_at`, `metadata` (`JSONB` / `JSON`).
5. **`documents`**: `id` (UUID PK), `title`, `original_filename`, `storage_key` (unique), `file_type` (`pdf/docx/txt`), `file_size` (`>0`), `checksum`, `status` (`uploaded/processing/indexed/failed/deleted`), `uploaded_by` (`FK users.id ON DELETE RESTRICT`), `created_at`, `updated_at`, `indexed_at`, `error_message`. Partial unique index `uq_documents_active_checksum` (`status != 'deleted'`).
6. **`document_chunks`**: `id` (UUID PK), `document_id` (`FK documents.id ON DELETE CASCADE`), `chunk_index` (`>=0`), `content` (`Text`), `embedding` (`vector(768)`), `token_count` (`>0`), `metadata` (`JSONB` page/heading), `created_at`. Unique `(document_id, chunk_index)`; HNSW index `ix_document_chunks_embedding_hnsw` (`vector_cosine_ops`).
7. **`document_blobs`**: `id` (UUID PK), `storage_key` (unique `VARCHAR(512)`), `document_id` (nullable `FK documents.id ON DELETE CASCADE`), `content_bytes` (`BYTEA`), `content_type`, `file_size` (`>0`), `checksum_sha256` (`VARCHAR(64)`), `created_at`. Partial unique index `uq_document_blobs_document_id` (`document_id IS NOT NULL`). Isolated so normal `documents`/`document_chunks` queries never scan binary payloads.
8. **`conversations`**: `id` (UUID PK), `employee_id` (`FK users.id ON DELETE RESTRICT`), `title`, `created_at`, `updated_at`, `deleted_at` (soft delete).
9. **`messages`**: `id` (UUID PK), `conversation_id` (`FK conversations.id ON DELETE RESTRICT`), `role` (`user/assistant`), `content`, `provider`, `model_name`, `latency_ms` (`>=0`), `token_usage` (`JSONB`), `created_at`.
10. **`message_citations`**: `id` (UUID PK), `message_id` (`FK messages.id ON DELETE RESTRICT`), `document_id` (`FK documents.id ON DELETE RESTRICT`), `chunk_id` (`FK document_chunks.id ON DELETE SET NULL`), `source_chunk_id`, `document_title_snapshot`, `original_filename_snapshot`, `page_number`, `supporting_excerpt`, `relevance_score` (`-1..1`), `citation_rank` (`>=0`). *(Snapshots preserve citation text cleanly even after `DocumentBlob` and `DocumentChunk` deletion!)*
11. **`feedback`**: `id` (UUID PK), `message_id` (`FK messages.id ON DELETE RESTRICT`), `employee_id` (`FK users.id ON DELETE RESTRICT`), `rating` (`helpful/unhelpful`), `reason`, `created_at`, `updated_at`. Unique `(message_id, employee_id)`.
12. **`usage_events`**: `id` (UUID PK), `employee_id` (`FK users.id ON DELETE RESTRICT`), `conversation_id` (`FK conversations.id ON DELETE SET NULL`), `message_id` (`FK messages.id ON DELETE SET NULL`), `provider`, `model_name`, `input_tokens`, `output_tokens`, `latency_ms`, `status` (`success/no_evidence/error/rate_limited/timeout`), `created_at`.

---

## 6. Complete Configuration & Environment Reference

Root `.env` sits at `C:\TinyLM\.env` (Git-ignored by `.gitignore`). `load_project_dotenv()` loads keys cleanly in non-test runs without overriding explicitly exported process env vars.

| Variable | Purpose | Req / Opt | Used By | Safe Placeholder Example |
|---|---|---|---|---|
| `DATABASE_URL` | PostgreSQL/SQLite DSN (normalized to `+psycopg`) | Required (DB) | `database.py`, `alembic/env.py`, `config.py` | `postgresql+psycopg://USER:PASS@HOST-pooler.neon.tech/neondb?sslmode=require` |
| `JWT_SECRET` | HS256 signing secret (`>= 32` chars) | Required (Auth) | `config.py`, `auth_routes.py`, `auth_dependencies.py` | `REPLACE_WITH_64_CHAR_HEX_SECRET` |
| `GEMINI_API_KEY` | Google Gemini Developer API key (`x-goog-api-key`) | Required (Gemini) | `config.py`, `llm_provider.py`, `embeddings.py` | `REPLACE_WITH_GEMINI_KEY` |
| `DOCUMENT_STORAGE_PROVIDER` | `local`, `neon_db`, or `cloudflare_r2` | Optional (`local` default) | `config.py`, `lifespan.py`, `storage.py` | `neon_db` |
| `EMBEDDING_PROVIDER` | `deterministic` or `gemini` | Optional (`deterministic` default) | `config.py`, `lifespan.py`, `embeddings.py` | `gemini` |
| `LLM_PROVIDER` | `gemini` or `tinylm` | Optional (`gemini` default) | `config.py`, `lifespan.py`, `llm_provider.py` | `gemini` |
| `GEMINI_MODEL` | Generation model ID | Optional (`gemini-3.5-flash-lite`) | `config.py`, `GeminiProvider` | `gemini-3.5-flash-lite` |
| `GEMINI_EMBEDDING_MODEL` | Embedding model ID | Optional (`gemini-embedding-001`) | `config.py`, `GeminiEmbeddingProvider` | `gemini-embedding-001` |
| `EMBEDDING_DIMENSION` | Vector length (`64..3072`) | Optional (`768`) | `config.py`, `embeddings.py`, `models.py` | `768` |
| `GEMINI_TIMEOUT_SECONDS` | Generation HTTP timeout (`1..120`) | Optional (`20.0`) | `config.py`, `GeminiProvider` | `20` |
| `COOKIE_SECURE` | `false` (HTTP `SameSite=Lax`) / `true` (HTTPS `SameSite=None; Secure`) | Optional (`false`) | `config.py`, `auth_routes.py` | `false` (local) / `true` (HTTPS prod) |
| `TINYLM_ALLOWED_ORIGINS` | Comma-list or JSON CORS origins (`CORS_ALLOWED_ORIGINS` alias; `*` forbidden) | Optional (`localhost` defaults) | `config.py`, `app.py` | `https://your-app.vercel.app` |
| `FRONTEND_BASE_URL` | Base origin for legacy invite links | Optional (`http://localhost:5173`) | `config.py`, `auth_routes.py` | `https://your-app.vercel.app` |
| `TINYLM_HOST` / `TINYLM_PORT` | Uvicorn bind host/port | Optional (`127.0.0.1:8000`) | `config.py`, `main.py` | `127.0.0.1` / `8000` |
| `TINYLM_FAIL_FAST_ON_STARTUP` | Re-raise DB/storage/model startup errors | Optional (`false`) | `config.py`, `lifespan.py` | `true` (cloud prod) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Access JWT TTL (`15`) | Optional | `config.py`, `auth_routes.py` | `15` |
| `REFRESH_TOKEN_EXPIRE_DAYS` | Refresh session TTL (`7`) | Optional | `config.py`, `auth_routes.py` | `7` |
| `INVITATION_TOKEN_EXPIRE_HOURS` | Invite/activation expiry (`72`) | Optional | `config.py`, `admin_employee_routes.py` | `72` |
| `EXPOSE_DEV_INVITE_URL` | Return dev invite URL on legacy `/invitations` | Optional (`false`, fail-closed) | `config.py`, `lifespan.py` | `false` |
| `LOGIN_MAX_ATTEMPTS` / `LOGIN_WINDOW_SECONDS` | Brute-force lockout (`5` / `300s`) | Optional | `config.py`, `auth_routes.py` | `5` / `300` |
| `LOCAL_DOCUMENT_STORAGE_DIR` | Local store dir when `DOCUMENT_STORAGE_PROVIDER=local` | Optional (`data/document_store`) | `config.py`, `LocalDocumentStorage` | `data/document_store` |
| `MAX_UPLOAD_FILE_BYTES` | Upload size cap (`15728640` = 15 MB) | Optional | `config.py`, `app.py`, `storage.py` | `15728640` |
| `R2_ENDPOINT_URL`, `R2_BUCKET_NAME`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | Cloudflare R2 S3 credentials | Only if `cloudflare_r2` | `lifespan.py`, `CloudflareR2Storage` | *(unused with `neon_db`)* |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | Chunk chars (`500` / `100`) | Optional | `config.py`, `document_routes.py` | `500` / `100` |
| `RAG_TOP_K`, `RAG_MIN_SIMILARITY`, `RAG_SEMANTIC_MIN_SIMILARITY`, `RAG_MAX_CONTEXT_CHARS`, `MAX_OUTPUT_TOKENS` | RAG retrieval & generation bounds (`5`, `0.15`, `0.58` semantic floor, `3000`, `512`) | Optional | `config.py`, `chat_routes.py`, `rag_answer.py` | `5`, `0.15`, `0.58`, `3000`, `512` |
| `TRUSTED_PROXY_IPS` | Comma-list or `render` preset of trusted proxy CIDRs for `X-Forwarded-For` | Optional (`""` = ignore header) | `config.py`, `security.py`, `auth_routes.py` | `render` (Render deploy) |
| `TINYLM_ENABLE_LEGACY_GENERATE` | Override legacy PyTorch `/api/generate` activation (`None` = disabled in Gemini mode) | Optional (`None`) | `config.py`, `lifespan.py`, `routes.py` | `false` / unset (Gemini mode) |
| `CHAT_MAX_QUESTION_CHARS`, `CHAT_RATE_LIMIT_MAX_REQUESTS`, `CHAT_RATE_LIMIT_WINDOW_SECONDS` | Chat input & rate limits (`2000`, `20`, `60s`) | Optional | `config.py`, `chat_routes.py` | `2000`, `20`, `60` |
| `TINYLM_CHECKPOINT_PATH`, `TINYLM_VOCAB_PATH`, `TINYLM_MERGES_PATH`, `TINYLM_TOKENIZER_TYPE`, `TINYLM_DEVICE` | Legacy TinyLM BPE-512 paths | Optional | `config.py`, `lifespan.py` | `checkpoints/bpe_512/best.pt` |
| `TINYLM_LOAD_DOTENV` / `TINYLM_DISABLE_DOTENV` | Force/disable `.env` loading inside Python | Optional | `config.py` | *(unset normally)* |
| `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_FULL_NAME`, `BOOTSTRAP_ADMIN_PASSWORD` | One-time CLI admin setup inputs (transient only) | Optional (CLI) | `bootstrap_admin.py` | *(supply via temporary env)* |
| `VITE_API_BASE_URL` | Frontend build-time backend origin (`""` uses Vite dev proxy) | Optional (`""`) | `frontend/src/services/apiClient.ts` | `https://your-api.onrender.com` |

*Current local/staging `.env` sets*: `DATABASE_URL`, `GEMINI_API_KEY`, `JWT_SECRET`, `DOCUMENT_STORAGE_PROVIDER=neon_db`, `EMBEDDING_PROVIDER=gemini`, `LLM_PROVIDER=gemini`, with `COOKIE_SECURE=false` for local HTTP testing. Never edit `.env` to commit or share, and never set `COOKIE_SECURE=true` unless both frontend and backend are served over HTTPS.

---

## 7. Local Development, Testing & Maintenance Guide (Windows PowerShell)

*Note: Commands that write/migrate the database are explicitly marked `[DB WRITE / MIGRATION]` — do NOT execute blindly.*

1. **Activate Python virtual environment**:
   ```powershell
   C:\TinyLM\.venv\Scripts\Activate.ps1
   ```
2. **Install backend dependencies** *(adds/updates packages in `.venv`)*:
   ```powershell
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. **Start FastAPI backend**:
   ```powershell
   .venv\Scripts\python.exe -m backend.main
   # Or with reload / explicit proxy headers:
   .venv\Scripts\python.exe -m uvicorn backend.app:create_app --factory --host 127.0.0.1 --port 8000 --reload
   ```
4. **Start React frontend dev server** *(proxies `/api` & `/health` -> `127.0.0.1:8000`)*:
   ```powershell
   npm.cmd --prefix C:\TinyLM\frontend run dev
   ```
5. **Build frontend production bundle**:
   ```powershell
   npm.cmd --prefix C:\TinyLM\frontend run build
   ```
6. **Run full backend test suite** *(isolated from `.env` automatically)*:
   ```powershell
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
   ```
7. **Run frontend unit tests (Vitest)**:
   ```powershell
   npm.cmd --prefix C:\TinyLM\frontend run test
   ```
8. **Check current live Alembic revision** *(read-only)*:
   ```powershell
   .venv\Scripts\python.exe -m alembic current
   ```
9. **Inspect Alembic migration history** *(read-only)*:
   ```powershell
   .venv\Scripts\python.exe -m alembic history -v
   ```
10. **Create / apply a new migration safely**:
    - Autogenerate revision script `[LOCAL FILE WRITE]`: `.venv\Scripts\python.exe -m alembic revision --autogenerate -m "describe change"`
    - Preview SQL without executing `[READ-ONLY]`: `.venv\Scripts\python.exe -m alembic upgrade head --sql`
    - Apply forward migration `[DB WRITE / MIGRATION]`: `.venv\Scripts\python.exe -m alembic upgrade head`
11. **Inspect backend health** *(while backend is running on port 8000)*:
    ```powershell
    Invoke-RestMethod -Uri http://127.0.0.1:8000/health
    ```
12. **Troubleshoot database connection**:
    - Check `.env` `DATABASE_URL` includes `?sslmode=require` and uses Neon `-pooler` hostname.
    - Verify `psycopg` is installed (`.venv\Scripts\python.exe -c "import psycopg; print(psycopg.__version__)"`).
    - Allow ~1–3 seconds if Neon serverless compute auto-suspended after 5 min idle.
13. **Troubleshoot Gemini API connection**:
    - Verify `GEMINI_API_KEY` in `.env` has no stray spaces/quotes and Free Tier quota (`RPM`/`RPD`) was not hit (`429`).
    - Confirm `GEMINI_MODEL` (`gemini-3.5-flash-lite`) and `GEMINI_EMBEDDING_MODEL` (`gemini-embedding-001`) are valid API model IDs.
14. **Troubleshoot frontend/backend CORS**:
    - Local Vite dev uses `vite.config.ts` proxy (`VITE_API_BASE_URL=` empty -> same origin `http://localhost:5173`).
    - Cross-origin deployments require exact scheme + host + port (no trailing slash) in `TINYLM_ALLOWED_ORIGINS`, plus `COOKIE_SECURE=true` only over HTTPS.
15. **Troubleshoot document ingestion**:
    - Uploads fail with `413` above `15 MB`; `422` if file signature spoofs extension or TXT contains null bytes; `status='failed'` in DB with sanitized `error_message` if PDF is encrypted or scanned image-only without OCR text layer.

---

## 8. Deployment Configuration Reference & Known Limitations

- **Recommended Hosting Stack (`₹0/month` Personal Learning / Synthetic Demo ONLY)**:
  - **Frontend**: Vercel Hobby (`frontend/` root, `npm run build` -> `dist/`, build env `VITE_API_BASE_URL=https://<api>`, configured with `frontend/vercel.json` for SPA fallback + security headers). **Ineligible for commercial company production** per Vercel Hobby ToS.
  - **Backend**: Render Free (`512 MB RAM`, `0.1 vCPU`, `15-min` sleep, `--workers 1 --proxy-headers`; Gemini mode skips eager PyTorch/TinyLM loading to conserve RAM and returns HTTP `403` on `/api/generate`).
  - **Database & Blobs**: Neon Free PostgreSQL (`1 GB` storage, `100 CU-hours/month`, `5-min` auto-suspend).
  - **AI**: Gemini Developer Free Tier (**Permits Google human review & training on unpaid inputs — NEVER upload real confidential company documents without upgrading to Paid/DPA tier!**).
- **Known Architectural Limitations & Pending Improvements**:
  - Single-worker in-memory rate limiters reset on container restart/sleep.
  - Legacy `get_admin_analytics` aggregates `UsageEvent`/`Document` in Python rather than SQL `GROUP BY`; `admin_list_conversations` performs per-row message count queries.
  - Very large dense text PDFs/TXTs run chunk embeddings synchronously during the HTTP upload request.
  - No automated off-site `pg_dump` schedule or DB quota alert webhook is configured yet.


---

## 9. Release history and verified deployment state — 2026-12-28

### 9.1 Merged dependency and frontend migration phases

The Phase 68 application release commit is `360830d82df3575d95d45cb3bb75bc8e50494b9d`. Phase 69's documentation-only closeout is merged as `a79fe6bb4466a5f28801eb2e556020bf0aaeffa7`; Phase 70's acceptance-backlog reconciliation then merged as `1374ee5d57dd31d1fabfdcb5d1251a975d7d5572`, the current protected `master` tip. No application source changed after the Phase 68 code release.

| Phase | Pull request | Merge commit | Verified change |
|---|---:|---|---|
| 57 | #50 | `d40802915c4a3087939c28ebf2af683d9b3104ac` | Add deterministic temporary-memory expiry boundary and employee-scoped cleanup tests to the protected quality gate using synthetic in-memory SQLite. |
| 64 | #60 | `1db2ad7c2aa9ea8e408b34c941c1f705cf93b9ca` | Pin FastAPI to the tested 0.169.1 minor line in application and Render requirements. |
| 65 | #62 | `0eb6a10530d9f159653baccd827ff6628684c9f6` | Upgrade `@testing-library/jest-dom` to 8.0.0 with a current-base lockfile. |
| 66 | #63 | `1108b6ae58104ed530137c4a09b1a46bd90ca763` | Upgrade the local CPU-only PyTorch dependency to 2.16.0; Render runtime requirements remain unchanged. |
| 67 | #64 | `94fc49825b64d7eaf37726008eeafae7ccf67e82` | Upgrade TypeScript to 7.1.2 and remove the unsupported `baseUrl` compiler option while preserving path aliases. |
| 68 | #65 | `360830d82df3575d95d45cb3bb75bc8e50494b9d` | Complete Tailwind CSS 4.3.5, PostCSS and CSS-first theme migration. |

Every merged phase passed its required pull-request validation. Phase 68's post-merge master checks also passed.

### 9.2 Verified hosting state

- Render Production service `warpdrive-assistant` auto-deployed the documentation-only master tip `1374ee5d57dd31d1fabfdcb5d1251a975d7d5572` as deployment `dep-dcp66l942hec73e5ob1g`, which reached `live` on 2026-12-28. Its application code is unchanged from Phase 68 commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`; startup completed and `/health/live` returned HTTP 200.
- Vercel Admin Production deployment `dpl_FHSDRCMhcBrHgeUtnhvP4YZqCPWT` and Employee Production deployment `dpl_H6rfN2AZNrGs2ASuoPJgZZS2qD5S` both reached `READY` on Phase 68 application-code commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`.
- Both canonical Vercel Production aliases returned HTTP 200. Their CSS assets returned HTTP 200 and contain the expected semantic background/foreground utilities and class-based dark-mode rules.
- The two matching Vercel Preview builds were separately verified as `READY` before the Production rollout.
- Hosting remains on existing free tiers; no plan upgrade or paid add-on was enabled.

### 9.3 Frontend/runtime version snapshot after Phase 68

- FastAPI: `0.169.1` (bounded minor line).
- Local CPU-only PyTorch: `2.16.0+cpu`; this is not part of Render's runtime requirements.
- Frontend TypeScript: `7.1.2`.
- Tailwind CSS and `@tailwindcss/postcss`: `4.3.5`.
- Testing Library `@testing-library/jest-dom`: `8.0.0`.

### 9.4 Security, privacy and spending guardrails

- The 2026-12-28 dependency/frontend rollout did not read or change secret values, Render environment variables, Neon databases, schema, Production user data, or document data.
- Production employee memory remains explicitly disabled (`MEMORY_ENABLED=false`) and must not be enabled as part of dependency maintenance. Any memory rollout requires a separate privacy and product-acceptance decision.
- Continue using synthetic data for automated and Preview acceptance. Do not create a Production user solely to satisfy a test.
- Preserve the strict ₹0 recurring-cost goal: existing Vercel Hobby, Render Free and Neon Free resources only. No paid backup, monitoring, or build-plan upgrade was enabled.

### 9.5 Remaining acceptance items that need an authorized human or separate test design

- **Employee-authenticated pilot smoke test:** one existing employee must sign in with their own credentials, complete a first chat/document-grounded interaction, and sign out. Separate employee credentials were not available to the release automation, so this must not be simulated by guessing credentials or creating a new Production account.
- **Direct cross-tenant API negative probe:** automated cross-tenant regression coverage and Preview isolation checks exist; the explicit browser/API probe expecting a not-found response is still recorded as an additional acceptance item.
- **Temporary-memory expiry cleanup:** TTL persistence and automated retention-boundary tests exist; an actual wall-clock wait through a live temporary row's expiry followed by cleanup has not been performed in this rollout.
- **Portable encrypted database dumps:** intentionally deferred for the synthetic-data learning/demo stage. Provider-side snapshots and isolated restore checks are the interim recovery posture. Revisit before real business data, scaling, or a major cutover; never store an unencrypted dump.

These are acceptance/operational follow-ups, not failures of the dependency/frontend phases 64–68. Preserve their scope and guardrails when planning the next phase.


## 10. Acceptance backlog synchronization — 2026-12-28

- GitHub issue #11 (MVP product readiness) was updated with Phase 57 retention-test merge evidence and the verified Phase 68 Render/Vercel Production rollout.
- GitHub issue #8 (deployment governance/recovery) was updated with the same current deployment evidence; its portable encrypted `pg_dump` work remains explicitly deferred by project decision.
- The prior Vercel deployment-history API 403 note in issue #11 is superseded: both Admin and Employee Production deployments were inspected through the connected Vercel API and are READY on the Phase 68 master code SHA.
- Existing automated regression tests verify cross-employee conversation access is hidden as 404 across read, update, delete, citations, feedback and follow-up operations; separate employee-memory tests also enforce owner isolation. A separate live Production negative probe remains an acceptance item, not a missing automated regression.
- Phase 57 tests verify the exact expiry boundary and employee-scoped cleanup in a synthetic in-memory database. They do not claim that a real Production temporary-memory row has reached expiry or that live Production cleanup has executed.
- The existing Production employee-memory flag remains `MEMORY_ENABLED=false`. Do not enable it or create Production test identities as part of these documentation/backlog tasks.
- Phase 70 makes no application, API, database, secret, environment-variable, hosting, or paid-plan changes.


## 11. Release and acceptance handover — 2026-12-29

### 11.1 Phase 71 and Phase 72 merge/deployment evidence

- Phase 71 PR #68 merged as `94741deabc2716fc9fc41e9e9508947ca90cf27b`. It reconciled stale deployment claims across the README and knowledge base and added a deployment truth handover.
- Phase 72 PR #69 merged as `e97681f7b1f74ea6bb816850a4eb37d21bb0beb6`. It adds a deterministic simulated SQLAlchemy query failure to the Phase 52 security tests for both chat request and login failed-attempt limiters.
- The Phase 72 regression asserts sanitized HTTP 503 responses, `service_unavailable` error codes, `Cache-Control: no-store`, rollback, and session closure. The protected quality gate passed: the main consolidated security/backend group reported 67 passed, with four additional targeted SQL aggregation/body replay checks passing; 16 frontend tests and the production Vite build succeeded. Python/JavaScript CodeQL, npm audit, pip-audit and Bandit passed.
- Render Production deployment `dep-dcpk4u0m7kps73b07rf0` reached **Live** on `e97681f`. The new instance completed application startup and Render logs recorded `GET /health/live` returning HTTP 200. This is a test/documentation-only commit; Phase 68 (`360830d`) remains the latest application-code release.
- Production remains on Render Free, one instance, auto-deploy from `master`, health path `/health/live`. No Production environment value, secret, database, tenant, or employee data was changed in Phases 71–72.

### 11.2 Preview environment status — read-only recheck

- The separate Render service `warpdrive-assistant-preview` (`srv-dcicvcmgekts73ekei10`) remains on branch `master`, Free plan, Singapore region, with Auto-Deploy disabled. Its most recent Live deployment is `1f235199fc97ae1eff013cfeaabf9cd2199f58e8` (Phase 56 route-loading resilience), older than current master.
- The service environment key-name inventory includes `DATABASE_URL`, `GEMINI_API_KEY`, `NEON_API_KEY`, `NEON_ORG_ID`, `NEON_PG_VERSION`, `NEON_REGION_ID`, and tenant provisioning flags. Values were not read.
- Because the actual `DATABASE_URL` target cannot be confirmed from the key-name inventory, do not trigger a Preview deployment, migration, employee activation/provisioning, document upload, or Gemini acceptance test until an authorized operator confirms in the Render Dashboard that it points to the dedicated Preview Neon project/branch, not Production.

### 11.3 Remaining acceptance items

1. **Existing Employee Production smoke test:** one authorized existing employee must use their own private credentials to sign in, complete a first document-grounded interaction, and sign out. No credentials should be shared with automation; do not create a Production test identity.
2. **Preview live end-to-end acceptance:** blocked pending direct confirmation that the hidden Preview `DATABASE_URL` targets the dedicated Preview Neon database. After confirmation, update/deploy the Preview service manually and use synthetic accounts/documents only.
3. **Direct cross-tenant Production negative probe:** optional and unperformed; automated cross-employee API and memory owner-isolation regressions already exist. Only run a direct live probe with a specific authorized, non-invasive test plan.
4. **Temporary-memory expiry:** the recorded temporary-memory row's `expires_at` is `2027-01-20T13:41:40Z` (2027-01-20 19:11:40 IST). Verify actual cleanup only after that deadline, and only if the row still exists and access is authorized.
5. **Portable encrypted `pg_dump` archives:** remain deferred for the synthetic-data demo stage; provider-side Neon snapshots and isolated restore checks remain the interim posture. Never create unencrypted local dumps.

Production `MEMORY_ENABLED=false` remains unchanged. Automated/Preview test data remains synthetic-only, and strict ₹0 recurring-cost guardrails remain in force.


## 12. Backend and frontend release split — 2026-12-29

### 12.1 Phase 74 application-code release

- Phase 74 PR #71 merged as `3e183dff69fa4e210f4c6cb03ac3874f8ac7020e`.
- The backend distributed-rate-limiter mixin now converts SQLAlchemy failures from both the session-factory provider and the session factory/pool-checkout step into the existing `RateLimitUnavailableError`. Session creation is inside the guarded database-operation block; rollback and close are conditional on a Session having been created.
- Endpoint-level regressions verify chat provider failure and login session-creation failure both return sanitized HTTP 503, `service_unavailable`, and `Cache-Control: no-store`, without disclosing underlying DB exception messages.
- PR and post-merge master quality gate, employee-memory tests, Python/JavaScript CodeQL, npm audit, pip-audit and Bandit all passed.
- Render Production deployment `dep-dcpkc5q9lscs73eg4u8g` reached **Live** on `3e183dff69fa4e210f4c6cb03ac3874f8ac7020e`. New instance startup completed and Render logs recorded `GET /health/live` HTTP 200. Production service remains Free, one instance, auto-deploy from `master`, health path `/health/live`.

### 12.2 Separate frontend release state

- The latest backend application-code release is now Phase 74 commit `3e183df`.
- The latest Admin/Employee frontend production build remains Phase 68 commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`; Phase 74 changed only backend rate-limiter code, tests and documentation, not frontend source.
- Admin deployment `dpl_FHSDRCMhcBrHgeUtnhvP4YZqCPWT` and Employee deployment `dpl_H6rfN2AZNrGs2ASuoPJgZZS2qD5S` remain the previously verified READY deployments on `360830d`.

### 12.3 Safety and acceptance

- Production `MEMORY_ENABLED=false` remains unchanged.
- No Production database rows, schema, employee accounts, documents, or chat messages were changed by Phase 74.
- No secret values or environment variables were changed; Render remains on the existing Free plan and strict ₹0 recurring-cost guardrails.
- Preview service `srv-dcicvcmgekts73ekei10` remains gated until its hidden `DATABASE_URL` target is confirmed as the dedicated Preview Neon database in Render Dashboard. Do not run Preview migrations/provisioning before confirmation.
- Existing Employee Production pilot remains human-dependent; the recorded temporary-memory expiry remains `2027-01-20T13:41:40Z` (2027-01-20 19:11:40 IST); optional live cross-tenant probe remains unperformed; portable encrypted dumps remain deferred.


## 13. Phase 76 backend release and current production handover — 2026-12-29

### 13.1 Phase 76 application-code release

- Phase 76 PR #73 merged into protected `master` as `945237e2209032512b9b6509b9fbc0005f7b3794`.
- The distributed rate-limiter mixin now catches SQLAlchemy failures during `Session.close()` / connection release, logs only the exception class name, and raises the existing sanitized `RateLimitUnavailableError` so chat and login receive the normal HTTP 503 / `service_unavailable` / `Cache-Control: no-store` response.
- Synthetic endpoint regressions use SQLite-backed wrapper sessions that close their real Session and then raise a simulated SQLAlchemy cleanup failure. Both chat and login responses are checked for the correct status, cache header and error code, and for absence of driver-error text.
- Post-merge master quality gate, Python and JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit all passed. Master workflow runs: `52459461306` (quality gate), `52459461438` (CodeQL), and `52459461298` (dependency/security scans).
- Render Production deployment `dep-dcpkjv7b9u1s738jolr0` reached **Live** on `945237e`. Build and deploy events succeeded; the new instance reported application startup complete, Uvicorn running, and `GET /health/live` HTTP 200.

### 13.2 Separate backend and frontend deployment revisions

- Latest backend application-code release: Phase 76 commit `945237e2209032512b9b6509b9fbc0005f7b3794`, deployed Live on Render Free.
- Latest frontend Production build: Phase 68 commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`. Admin deployment `dpl_FHSDRCMhcBrHgeUtnhvP4YZqCPWT` and Employee deployment `dpl_H6rfN2AZNrGs2ASuoPJgZZS2qD5S` remain READY on that frontend SHA; Phases 74 and 76 changed backend code only.
- Phase 75's Phase 74 release statement was accurate at its verification point and is superseded for the current backend tip by Phase 76.

### 13.3 Guardrails and outstanding acceptance

- Production `MEMORY_ENABLED=false` remains unchanged.
- No Production users, employee documents, chat messages, tenant records, or database schema were modified by Phase 76.
- No secret values, Render environment variables, Vercel project settings, Neon configuration, or paid services were changed.
- Preview live tests remain blocked until an authorized operator confirms the separate Preview Render service's hidden `DATABASE_URL` targets the dedicated Preview Neon database/branch. Do not deploy, migrate, or provision Preview resources before that confirmation.
- Existing Employee-owned Production pilot remains human-dependent; direct Production cross-tenant probe remains optional/unperformed; temporary-memory cleanup must wait until `2027-01-20T13:41:40Z` (2027-01-20 19:11:40 IST) and require authorized access if the row still exists; portable encrypted `pg_dump` remains deferred.
- Continue synthetic-only automated and Preview testing, preserve the strict ₹0 recurring-cost goal, and do not enable Production memory without separate privacy/retention approval.


## 14. Phase 78 rate-limiter consumer coverage — 2026-12-29

- Added endpoint-level SQLAlchemy outage regressions for employee email check, employee activation and employee memory list, which consume the shared distributed limiter implementations through distinct application state instances.
- Tests assert fail-closed HTTP 503, `service_unavailable`, `Cache-Control: no-store`, and absence of simulated database error text. They use only the existing synthetic SQLite test harness.
- This is test-only; no application runtime code, Production setting/data/schema/secret, Preview resource, or paid plan is changed. Production `MEMORY_ENABLED=false` and ₹0 recurring-spend guardrails remain unchanged.


## 15. Phase 79 Admin MFA rate-limiter outage regression — 2026-12-29

- Added a synthetic endpoint-level test for `POST /api/auth/mfa/verify`, which shares the distributed login limiter but uses a distinct MFA challenge path.
- A valid short-lived challenge token is generated for a synthetic in-memory SQLite Admin fixture; the limiter's factory provider raises a simulated SQLAlchemy error before MFA user/secret verification proceeds.
- The test requires sanitized HTTP 503, `service_unavailable`, `Cache-Control: no-store`, and no leakage of simulated database error text.
- Test-only change. No production MFA users/challenges, credentials, data, schema, secrets, or environment settings are touched. Production `MEMORY_ENABLED=false` and the strict ₹0 recurring-cost constraint remain unchanged.


## 16. Phase 80–81 rate-limiter transaction failure coverage — 2026-12-29

### 16.1 Phase 80 rollback failure (PR #77)

- Phase 80 PR #77 merged into protected `master` as `c72ecaee754a821439b2520967a06c41627a8195`.
- The synthetic wrapper Session allows the limiter database operation to fail, then separately raises a second SQLAlchemy error from `rollback()`; `close()` still delegates to the real SQLite Session.
- Chat and login endpoints both return sanitized HTTP 503 / `service_unavailable` / `Cache-Control: no-store`; neither query nor rollback error text is exposed. Tests verify rollback and close are attempted for both requests.
- PR checks and post-merge master product quality, CodeQL (Python and JavaScript/TypeScript), npm audit, pip-audit and Bandit all passed.
- Render Production deployment `dep-dcpkv0nb9u1s738k5jgg` reached **Live** on `c72ecaee`; application startup completed and `/health/live` returned HTTP 200.

### 16.2 Phase 81 commit failure (PR #78)

- Phase 81 PR #78 merged into protected `master` as `ebd48b018305c80f3c0e969ed53eea116f70b988`.
- Synthetic chat and login tests now force `Session.commit()` to raise SQLAlchemyError after the limiter query/insert path. The wrapper delegates rollback/close to the real SQLite Session and counts each call.
- Both routes return sanitized HTTP 503 / `service_unavailable` / `Cache-Control: no-store`; internal database error text is not returned. The chat test verifies the failed transaction did not persist a rate-limit event.
- Post-merge master product quality gate, Python and JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit all passed. Workflow runs: `52463118124` (quality gate), `52463118194` (CodeQL), and `52463118149` (dependency/security scans).
- Render Production deployment `dep-dcpl0ubbc2fs73a031qg` reached **Live** on `ebd48b018305c80f3c0e969ed53eea116f70b988`; the replacement instance completed startup and `/health/live` returned HTTP 200.

### 16.3 Runtime-versus-test scope

- Phase 76 commit `945237e` remains the latest runtime application-code change. Phases 77–81 changed Markdown documentation and/or synthetic regression tests only.
- The current Render master deployment is Phase 81 `ebd48b0`; it includes the Phase 76 runtime source plus the later test and documentation changes.
- The Admin and Employee Vercel Production frontends remain on Phase 68 code SHA `360830d`; none of Phases 77–81 changed frontend source.
- Production `MEMORY_ENABLED=false`, synthetic-only testing, and strict ₹0 recurring spend remain unchanged.

## 17. Current release and acceptance handover — 2026-12-29

- Current protected `master`: `ebd48b018305c80f3c0e969ed53eea116f70b988`; no open PRs were present when Phase 82 began.
- Render Production: deployment `dep-dcpl0ubbc2fs73a031qg` is **Live** on the current master tip; application startup completed and health checks returned HTTP 200.
- Latest runtime backend code: Phase 76 `945237e`. Latest frontend Production code: Phase 68 `360830d` for both Admin and Employee portals.
- The remaining operational gates are unchanged: Preview deployment/live tests require an authorized operator to confirm the hidden Preview `DATABASE_URL` points to the dedicated Preview Neon branch; an existing Employee must perform their own Production pilot; the optional direct live Production cross-tenant probe remains unperformed; temporary-memory cleanup waits until `2027-01-20T13:41:40Z` and must be authorized if the row still exists; portable encrypted `pg_dump` remains deferred.
- Production `MEMORY_ENABLED=false` remains unchanged. Do not create Production test identities or write Production test data. Keep all tests synthetic and preserve the strict ₹0 recurring-cost constraint.


## 18. Phase 83 rate-limiter flush failure regression — 2026-12-29

- Added a synthetic SQLAlchemy failure test for the explicit `Session.flush()` call in the distributed login limiter's failed-attempt recording path.
- The test verifies `POST /api/auth/login` returns sanitized HTTP 503 / `service_unavailable` / `Cache-Control: no-store`, does not expose the simulated DB error, attempts rollback, and closes both the preliminary `is_blocked` Session and the failed `record_failure` Session.
- The pending limiter event is checked after the request to confirm it was not persisted after flush failure.
- Test-only change using the existing synthetic SQLite fixture. No runtime code, Production identities/data/schema/secrets/environment, Preview deployment, or paid services are changed. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.


## 19. Phase 83 flush-failure release and current production state — 2026-12-29

### 19.1 Phase 83 merge and regression

- Phase 83 PR #80 merged into protected `master` as `5c1c0b2414db061ae86e0d6bcf2aecc2a708cca0`.
- The new synthetic regression forces `Session.flush()` to raise SQLAlchemyError while the login limiter records an intentionally failed login attempt for the in-memory SQLite Alice fixture.
- The endpoint returns sanitized HTTP 503 / `service_unavailable` / `Cache-Control: no-store`; internal DB error text is absent; rollback is attempted; both the read-only `is_blocked` Session and failed `record_failure` Session are closed; and no failed-attempt event persists.
- All five post-merge master checks passed: product quality gate, Python CodeQL, JavaScript/TypeScript CodeQL, npm audit, pip-audit and Bandit.
- Render Production deployment `dep-dcpl8v49v7es73f2j3ug` reached **Live** on Phase 83 master. The replacement instance logged application startup complete, Uvicorn running, and `/health/live` HTTP 200.

### 19.2 Current runtime/source split

- Latest runtime backend application-code change remains Phase 76 commit `945237e2209032512b9b6509b9fbc0005f7b3794`. Phases 77–83 are documentation and regression tests only.
- Current Render master deployment is Phase 83 `5c1c0b2`, with Phase 76 runtime source plus subsequent test/documentation files.
- Admin and Employee Vercel Production builds remain on Phase 68 SHA `360830d82df3575d95d45cb3bb75bc8e50494b9d`; Phases 77–83 changed no frontend source.

### 19.3 Acceptance and guardrails

- Preview live acceptance remains blocked until an authorized operator verifies the separate Preview Render service's hidden `DATABASE_URL` targets the dedicated Preview Neon database/branch.
- An existing Employee must perform their own Production sign-in, first grounded interaction and sign-out; do not collect their credentials or create a Production test user.
- The optional live Production cross-tenant negative probe remains unperformed pending an authorized non-invasive test plan.
- The recorded temporary-memory cleanup check remains after `2027-01-20T13:41:40Z` (2027-01-20 19:11:40 IST), only if the row still exists and access is authorized.
- Portable encrypted `pg_dump` remains deferred. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged; keep automated tests synthetic-only.


## 20. Phase 85 refresh-token database failure handling — 2026-12-29

- Hardened POST /api/auth/refresh so SQLAlchemy failures during token lookup, replacement-token flush, rotation/audit persistence, or commit trigger a rollback attempt and sanitized HTTP 503 response.
- Replacement refresh cookies are emitted only after successful transaction commit; failed rotation must leave the original token active and no replacement token persisted.
- Added synthetic SQLite regression coverage for lookup, flush, and commit failures, including no-store headers, sanitized errors, rollback/session closure, and persisted token-state verification.
- No Production or Preview database access, migrations, deployment, user data, secrets, or environment variables were changed. Production MEMORY_ENABLED=false and strict ₹0 recurring spend remain unchanged.


## 21. Phase 86 refresh-token rollback failure regression — 2026-12-29

- Added a synthetic SQLite endpoint regression where refresh-token rotation fails during flush and the route's first rollback attempt also raises SQLAlchemyError.
- The database dependency's cleanup retry is verified to complete; the endpoint still returns sanitized HTTP 503 / `service_unavailable` / `Cache-Control: no-store`, with no internal database details and no replacement refresh cookie.
- The original synthetic refresh token remains active and no replacement token is persisted.
- Test-only change. No Production or Preview database access, migration, deployment, user data, secrets, or environment variables were changed. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.


## 22. Phase 87 logout database failure handling — 2026-12-29

- Hardened POST /api/auth/logout so SQLAlchemy failures during refresh-token lookup, audit persistence, or revocation commit trigger a rollback attempt and a sanitized HTTP 503 response.
- The endpoint does not report successful logout or clear the browser cookie when database revocation cannot be confirmed.
- Added synthetic SQLite regressions for lookup and commit failures, checking no-store headers, sanitized errors, rollback/session cleanup, absence of a replacement/clearing cookie, and preservation of the original token state.
- No Production or Preview database access, migrations, deployments, user data, secrets, or environment variables were changed. Production MEMORY_ENABLED=false and strict ₹0 recurring spend remain unchanged.


## Phase 88 — Admin MFA transaction fail-closed handling

- Added a shared authentication transaction commit boundary that attempts rollback and returns a sanitized HTTP 503 on SQLAlchemy commit failure.
- Admin MFA setup, confirmation, recovery-code regeneration, and disable use the guarded commit path.
- Session-rotation refresh cookies are deferred until after the transaction commits successfully, preventing clients from receiving a refresh token for an uncommitted session.
- Added a synthetic regression for commit and rollback failure handling. No Production or Preview database access, deployments, secrets, environment variables, or user data changes.


## Phase 89 — Invitation lifecycle transaction fail-closed handling

- Admin invitation creation, revocation, and employee invitation acceptance now use the shared guarded authentication commit boundary.
- SQLAlchemy commit failures attempt rollback and return a sanitized HTTP 503.
- The tenant-provisioning dispatcher is woken only after a successful invitation-acceptance commit.
- Existing invitation-delivery provider ordering is unchanged; delivery/outbox redesign is out of scope. No Production or Preview database access, migrations, deployments, secrets, environment variables, or user data changes.


## Phase 90 — Encrypted invitation delivery outbox

- Invitation creation now persists an encrypted delivery-outbox row in the same transaction as the invitation and audit record; the provider is never called before that commit.
- Raw invitation tokens remain SHA-256 hashed in the invitation table and are separately AES-GCM encrypted in the outbox with invitation-ID associated data. The dispatcher clears encrypted token material after successful delivery or when an invitation is accepted, revoked, or expired.
- A bounded lifespan-managed worker atomically claims jobs, recovers stale leases, retries transient provider failures with exponential backoff, caps attempts at five, and logs only exception class names.
- Synthetic SQLite/Alembic tests cover token confidentiality and invitation binding, success, retry, explicit provider-negative results, and suppression for revoked invitations. Migration 20261229_0009 adds the outbox table.
- Delivery is at-least-once across the narrow crash window after a provider accepts a message but before the outbox success commit. A future external provider should use the invitation/job ID as its idempotency key where supported. No paid service or live email is used in this phase.
- Migration is code-only and not applied to Production or Preview. Production MEMORY_ENABLED=false, synthetic-only tests, and strict ₹0 recurring spend remain unchanged.


## Phase 91 — Invitation delivery worker session isolation

- The outbox worker now loads and validates delivery data in a short-lived database session, then closes that session before calling the delivery provider. Slow provider operations therefore do not hold database connections or transactions open.
- Delivery completion and failure updates reopen a fresh session and verify the job is still in progress with the same attempt count and lease timestamp. A stale worker cannot overwrite the state owned by a worker that recovered its lease.
- Added a synthetic regression that simulates lease recovery during provider execution and verifies the original worker cannot mark the recovered job delivered.
- Provider delivery remains at-least-once; this change protects database resource usage and state ownership but does not claim exactly-once email delivery. No Production or Preview database, migration, deployment, secret, environment variable, or user data was changed.


## Phase 92 — Invitation token key-domain separation

- New invitation outbox tokens use a dedicated HKDF salt and info context, separating their AES-GCM key from the tenant database URI encryption key even when the same configured master secret is used.
- Decryption retains compatibility with existing v1 outbox tokens encrypted using the former shared derivation, so pending jobs are not stranded during rollout.
- Synthetic tests cover the v2 prefix, round-trip, invitation-bound authentication, and legacy v1 decryption. No migration is required because the encrypted-token field already stores a versioned prefix.
- The existing master secret fallback remains unchanged in this phase; rotating TENANT_SECRET_ENCRYPTION_KEY still requires a separately planned key-rotation procedure for pending outbox jobs and tenant credentials. No Production/Preview operations or secret changes are made.


## Phase 93 — Invitation delivery idempotency contract

- Invitation provider messages now carry a stable idempotency key derived from the invitation UUID. The key remains identical across delivery retries, allowing a future provider integration to pass it through its supported idempotency header/API.
- Synthetic SQLite coverage verifies retry attempts reuse the same key. The development provider does not claim external deduplication; delivery remains at-least-once unless a future provider explicitly honors idempotency keys.
- No live email, paid provider, Production/Preview database, migration, deployment, secret, environment variable, or user data change.


## Phase 94 — Invitation worker transaction fail-closed handling

- Worker state commits use a guarded SQLAlchemy transaction boundary with rollback attempt and sanitized exception-class logging. Failed claim commits do not invoke the provider; failed outcome commits do not report delivery success and leave lease recovery available.
- Synthetic SQLite coverage injects a claim commit failure and verifies the job remains pending with zero attempts and no lease. No Production/Preview operation, migration, deployment, secret, environment variable, live email, paid service, or user data change.


## Phase 95 — Invitation outbox per-job failure isolation

- SQLAlchemy failures during one candidate's claim/delivery lifecycle are logged by exception class and isolated to that job; remaining candidates in the bounded batch continue processing.
- Synthetic SQLite regression injects a failure on the first of two jobs and verifies the second is delivered. No Production/Preview operation, migration, deployment, secret, environment variable, live email, paid service, or user data change.


- Phase 96: invitation delivery worker shutdown retains a live thread reference when bounded join times out, preventing a subsequent start from creating a duplicate worker. Synthetic regression verifies timeout, no duplicate start, and eventual cleanup. No Production/Preview operation or configuration change.


- Phase 97: invitation dispatcher start/stop transitions are serialized with a lifecycle lock. Concurrent start callers cannot create duplicate worker loops; timed-out shutdown continues to retain the live worker reference. Synthetic concurrency and shutdown-timeout regressions cover both protections. No Production/Preview operations or configuration changes.


- Phase 98: invitation dispatcher wakeups use a condition-backed generation counter, preserving notifications that arrive during active delivery batches and coalescing repeated signals safely. Synthetic regression verifies a wake during a blocked tick triggers the next poll promptly. No Production/Preview operations or configuration changes.

- Phase 99: invitation outbox processing pauses safely when the encryption key is absent or empty; pending jobs are not claimed, provider calls are not made, and retry budgets are preserved until configuration is restored. Synthetic regression covers the no-key case. No Production/Preview operations or configuration changes.

- Phase 100: synthetic regression verifies expired invitations are never delivered; the worker clears encrypted token material and leaves no retry or lease for inactive invitations. No Production/Preview operations or configuration changes.


## Phase 101 — Invitation delivery retry-ceiling cleanup

- Added a synthetic SQLite regression for a provider failure on the final allowed invitation-delivery attempt.
- Verified the job remains failed, the attempt count reaches the configured ceiling, encrypted token material is cleared, and no retry or lease is scheduled.
- A subsequent dispatcher poll does not reclaim the exhausted job or call the provider again.
- Test-only change. No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data change. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.


## Final security audit — rate-limiter log redaction

- Added a synthetic SQLite regression that injects fake database-connection and rollback-token strings into SQLAlchemy exceptions.
- Verified the endpoint returns sanitized HTTP 503 / `service_unavailable` / `Cache-Control: no-store`, and neither exception detail appears in the response or captured application logs.
- Verified rollback and Session close are attempted; logs contain exception class names only.
- Test-only change. No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data change. Production `MEMORY_ENABLED=false` and strict ₹0 recurring spend remain unchanged.

## Phase 102 — Invitation provider error redaction

- Added a synthetic provider exception containing a sensitive marker to the isolated SQLite invitation delivery regression.
- Verified only the exception class is persisted as `last_error`; the provider's exception message and sensitive marker are excluded from warning logs.
- Verified retryable failures retain encrypted token material and a retry schedule, preserving delivery recovery.
- Test-only change on a feature branch. No Production/Preview database, migration, deployment, secret, environment variable, live email, paid service, or user data change. Production memory settings and strict ₹0 recurring spend remain unchanged.
