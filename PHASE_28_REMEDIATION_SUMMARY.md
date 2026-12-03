# Phase 28 — Remediation & Handover Summary

> **Workspace:** `C:\TinyLM`
> **Primary Handover Document:** [`PROJECT_KNOWLEDGE_BASE.md`](PROJECT_KNOWLEDGE_BASE.md)
> **Execution Scope:** Complete project knowledge capture + all 9 Phase 27 P0/P1 remediations + post-edit verification (no Git commit/push, no DB migrations, no cloud deployment, `.env` and TinyLM checkpoints untouched).

---

## 1. Files Created & Modified

### Created
- [`PROJECT_KNOWLEDGE_BASE.md`](PROJECT_KNOWLEDGE_BASE.md) — Standalone handover reference (repository tree, file impact map, system workflow diagrams, API contracts, 12-table PostgreSQL schema, environment variables, Windows PowerShell maintenance commands, and known limitations).
- [`PHASE_28_REMEDIATION_SUMMARY.md`](PHASE_28_REMEDIATION_SUMMARY.md) — This summary report.
- [`frontend/vercel.json`](frontend/vercel.json) — Vercel SPA fallback rewrite (`/(.*) -> /index.html`) and browser security headers.
- [`tests/test_phase28_remediation.py`](tests/test_phase28_remediation.py) — Dedicated Phase 28 automated test suite (`6` tests).

### Modified
- [`backend/config.py`](backend/config.py) — Added `enable_legacy_generate` (`TINYLM_ENABLE_LEGACY_GENERATE`), `rag_semantic_min_similarity` (`RAG_SEMANTIC_MIN_SIMILARITY`, default `0.58`), `trusted_proxy_ips` (`TRUSTED_PROXY_IPS` with `"render"` preset expanding RFC6598/private proxy CIDRs), and `BackendSettings.is_legacy_tinylm_enabled()`.
- [`backend/security.py`](backend/security.py) — Added `extract_client_ip()` with strict right-to-left `X-Forwarded-For` stripping only when the direct TCP peer matches a configured trusted proxy CIDR.
- [`backend/lifespan.py`](backend/lifespan.py) — Deferred `from generation.engine import TinyLMInference` lazily inside `default_engine_factory()`, skipped loading TinyLM when `not resolved_settings.is_legacy_tinylm_enabled()`, and set `app.state.tinylm_disabled`.
- [`backend/llm_provider.py`](backend/llm_provider.py) — Deferred `from generation.engine import GenerationConfig` lazily inside `TinyLMProvider.generate_answer()` so PyTorch is never imported in Gemini mode.
- [`backend/routes.py`](backend/routes.py) — Deferred `GenerationConfig` import inside `generate_text()`, gated legacy `POST /api/generate` with HTTP `403` when `app.state.tinylm_disabled` is `True`, and updated `GET /health` to verify `llm_provider.is_ready()` when TinyLM is disabled (`ready: True`, `model_loaded: False`).
- [`backend/auth_routes.py`](backend/auth_routes.py) — Wired `extract_client_ip()` into `_client_ip()` and added `_validate_refresh_logout_csrf()` on `POST /api/auth/refresh` and `POST /api/auth/logout` validating `Origin`/`Referer` against `allowed_origins` plus requiring `X-Requested-With: WarpDrive|XMLHttpRequest` on HTTPS/`Sec-Fetch-Site: cross-site` cookie calls.
- [`backend/app.py`](backend/app.py) — Allowed `X-Requested-With` in `CORSMiddleware` `allow_headers`.
- [`backend/rag_answer.py`](backend/rag_answer.py) — Enforced `semantic_min_similarity` floor when `embedding_provider.is_semantic` is `True`, added `[NO_EVIDENCE]` instruction in `RAG_SYSTEM_PROMPT`, and added `_normalize_refusal_output()` to strip internal markers, set `has_evidence=False` / `usage_status="no_evidence"`, and clear spurious citations (`citations=[]`) on pure refusals while preserving citations on premise-correction answers.
- [`backend/chat_routes.py`](backend/chat_routes.py) — Passed `semantic_min_similarity=settings.rag_semantic_min_similarity` into `run_rag_answer_pipeline()`.
- [`frontend/src/services/apiClient.ts`](frontend/src/services/apiClient.ts) — Added `"X-Requested-With": "WarpDrive"` header on `refreshAccessToken()` and `makeHeaders()` in `apiRequest()`.
- [`frontend/package.json`](frontend/package.json) & `frontend/package-lock.json` — Upgraded `zod` to `^4.6.6` (`zod@4.6.6` resolved).

---

## 2. Phase 27 Remediation Status

| ID | Priority | Item | Implementation Status |
|---|---|---|---|
| **#1** | P0 | Vercel SPA rewrite (`/(.*) -> /index.html`) | **Fixed** in `frontend/vercel.json` |
| **#2** | P0 | Frontend CSP, `X-Frame-Options`, `nosniff`, `Referrer-Policy`, `Permissions-Policy` | **Fixed** in `frontend/vercel.json` |
| **#3** | P0 | Origin/Referer + custom header CSRF protection on `/api/auth/refresh` & `/logout` | **Fixed** in `backend/auth_routes.py`, `backend/app.py`, `frontend/src/services/apiClient.ts` |
| **#4** | P0 | Skip PyTorch / TinyLM loading in Gemini mode + check `llm_provider.is_ready()` on `/health` | **Fixed** in `backend/config.py`, `backend/lifespan.py`, `backend/llm_provider.py`, `backend/routes.py` |
| **#5** | P0 | Disable legacy `POST /api/generate` (`403`) in Gemini mode unless opted in | **Fixed** in `backend/routes.py` & `backend/config.py` (`TINYLM_ENABLE_LEGACY_GENERATE`) |
| **#6** | P0 | Upgrade `zod` (`>= 4.6.6`) to resolve High CVE `GHSA-mrhx-c7xc-m3w5` | **Fixed** (`zod@4.6.6`, `npm audit --omit=dev` reports `0` vulnerabilities) |
| **#7** | P1 | Trusted-proxy-aware `extract_client_ip()` ignoring untrusted `X-Forwarded-For` | **Fixed** in `backend/security.py`, `backend/config.py`, `backend/auth_routes.py` |
| **#8** | P1 | Semantic retrieval floor (`RAG_SEMANTIC_MIN_SIMILARITY`, default `0.58`) | **Fixed** in `backend/config.py`, `backend/rag_answer.py`, `backend/chat_routes.py` |
| **#9** | P1 | `[NO_EVIDENCE]` prefix & refusal detection suppressing spurious citations | **Fixed** in `backend/rag_answer.py` |

---

## 3. Verification Results Observed (After Final Edits)

1. **Focused Phase 28 Suite (`tests\test_phase28_remediation.py`):**
   `C:\TinyLM\.venv\Scripts\python.exe -m unittest tests\test_phase28_remediation.py -v` -> **Ran 6 tests in 4.227s — OK** (includes clean-process verification that `"torch" not in sys.modules` during Gemini-mode startup).
2. **Full Backend Suite:**
   `C:\TinyLM\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v` -> **Ran 189 tests in 142.680s — OK** (0 failures, 0 errors, 0 skips across all 16 test files).
3. **Frontend Build & Vitest:**
   - `npm.cmd --prefix C:\TinyLM\frontend run build` -> `✓ built in 16.89s` (clean TypeScript + Vite bundle).
   - `npm.cmd --prefix C:\TinyLM\frontend run test` -> **6 passed (6)** in `src/test/App.test.tsx`.
4. **Frontend Dependency Audit:**
   `npm.cmd --prefix C:\TinyLM\frontend audit --omit=dev` -> **found 0 vulnerabilities** (`zod@4.6.6` installed).
5. **Controlled Live Neon + Gemini Read-Only Compatibility Check (Zero DB Writes / Zero LLM Calls):**
   - Loaded `.env` via `load_backend_settings()` + `create_app(s)` against live Neon `neondb`:
     - `torch_loaded`: `False`
     - `tinylm_disabled`: `True`
     - `GET /health`: `200 {'status': 'ok', 'model_loaded': False, 'ready': True, 'detail': None}`
     - `POST /api/generate`: `403`
   - Read-only `VectorRetriever.retrieve()` queries using `gemini-embedding-001` at `min_similarity=0.58` against existing `neondb` chunks confirmed live semantic retrieval (`off_topic_hits: 5`, `on_topic_hits: 5`, `top_sim: 0.764`), empirically reinforcing why `[NO_EVIDENCE]` LLM refusal detection (`P1 #9`) is essential alongside `0.58` similarity filtering when off-topic queries share domain words such as `"policy"`.
6. **Model Checkpoint Integrity (`checkpoints/*.pt`):**
   All 6 `.pt` SHA-256 hashes verified bit-for-bit identical to baseline:
   - `checkpoints/best.pt`: `074AB51BD0D237EA3CFDB59680C16FF603A96EAF172C1BB78D4E337BB9261C79`
   - `checkpoints/bpe_512/best.pt`: `A77D03C19F858E161B6D6CC1F5B61BE375F4AC682662F7B6E3F6AE15BCD91EDA`
   - `checkpoints/bpe_512/latest.pt`: `12E5ECD9F28FCF81755D6966573FD1177AB88077A81B9BCACBA481CDDFA99932`
   - `checkpoints/expanded/best.pt`: `068C9FFC9C03F2DA83B22AE94A3BDA71420501878D917190FCFED21B5423807F`
   - `checkpoints/expanded/latest.pt`: `648F87290670DA9C7FE6FA8D92BFC2EFF6B369DEC3AE89AC1B43E8323BFC09D9`
   - `checkpoints/latest.pt`: `913E6AD9626DFEDC45CD8B8BFF5E6C9DAA0F3A9751FB9AB772AB8EDE457A028D`

---

## 4. Unexecuted Checks & Remaining Manual Steps Before Future Deployment

- **Not executed (by design):** Full 32-question live Gemini benchmark repeat (to preserve Free Tier RPD quota), `pip-audit` (not run), Git initialization/commit/push, and live Render/Vercel deployment.
- **Residual architectural caveats (deferred/low priority):**
  - Rate limiters remain single-worker in-memory (`--workers 1` required on Render Free tier).
  - Non-commercial / synthetic data only on Vercel Hobby + Gemini Free Tier.
- **When ready to deploy manually later:**
  1. Push clean repo (`git status` verified excluding `.env`, `.env.*`, `checkpoints/`, `data/document_store/`).
  2. Configure Render backend env vars (`DATABASE_URL`, `GEMINI_API_KEY`, `JWT_SECRET`, `COOKIE_SECURE=true`, `EXPOSE_DEV_INVITE_URL=false`, `TINYLM_FAIL_FAST_ON_STARTUP=true`, `TINYLM_ALLOWED_ORIGINS=https://<vercel-app>`, `FRONTEND_BASE_URL=https://<vercel-app>`, `TRUSTED_PROXY_IPS=render`, `DOCUMENT_STORAGE_PROVIDER=neon_db`, `EMBEDDING_PROVIDER=gemini`, `LLM_PROVIDER=gemini`) and start with `--workers 1 --proxy-headers`.
  3. Configure Vercel project root `frontend/` with build env `VITE_API_BASE_URL=https://<render-api>` (`vercel.json` is ready).
