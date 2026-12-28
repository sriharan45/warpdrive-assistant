# Phase 52 — Gemini External Data-Flow & Employee Privacy Assessment

**Status:** **NOT APPROVED FOR REAL EMPLOYEE OR CONFIDENTIAL COMPANY DATA** (Remains suitable for **synthetic / demo data only** until all governance, GCP billing/DPA, and project-attribution conditions below are explicitly satisfied.)

---

## 1. Architectural Reality Check (`MEMORY_ENABLED=false` Does Not Stop RAG Calls)

Setting `MEMORY_ENABLED=false`, `MEMORY_CLASSIFIER_USE_LLM=false`, and `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=false` prevents personal employee memory persistence/classification/injection, **but it does NOT disable normal Gemini chat generation or Gemini document/query embeddings**.

Whenever `LLM_PROVIDER=gemini` and `EMBEDDING_PROVIDER=gemini` are active, user queries, retrieved company policy excerpts, conversation history, and uploaded company document chunks are transmitted over HTTPS to Google's Gemini API (`https://generativelanguage.googleapis.com`).

---

## 2. Complete External Data-Flow Inventory

### Active in Current Production & Preview Configuration (`MEMORY_* = false`)

| Data Flow | Source Module & Function | Trigger Condition | Data Transmitted Externally | Upstream Endpoint | Currently Active? |
|---|---|---|---|---|---|
| **Answer Generation (`LLM_PROVIDER=gemini`)** | [`backend/llm_provider.py`](../backend/llm_provider.py) (`GeminiProvider.generate_answer`) called from [`backend/chat_routes.py`](../backend/chat_routes.py) -> `run_rag_answer_pipeline` | Every employee `/api/chat/ask` turn requiring policy RAG (`model=gemini-3.5-flash-lite`) | `RAG_SYSTEM_PROMPT`, employee's current `question`, same-conversation `history` (`role`/`content` turns), `<retrieved_documents>` XML-wrapped chunk excerpts (`max_context_chars`), and `current_date_iso` | `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` | **Yes** (`LLM_PROVIDER=gemini`) |
| **Query Embedding (`EMBEDDING_PROVIDER=gemini`)** | [`backend/embeddings.py`](../backend/embeddings.py) (`GeminiEmbeddingProvider.embed_query`) via `VectorRetriever.retrieve` | Every `/api/chat/ask` turn reaching vector retrieval | Retrieval query string (`question`, plus optional prior user turn from `_build_retrieval_query` and intent-aware leave keywords) | `https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:embedContent` | **Depends on `EMBEDDING_PROVIDER`** (`gemini` in Production/Preview; `deterministic` in offline tests) |
| **Document Chunk Embedding (`EMBEDDING_PROVIDER=gemini`)** | [`backend/embeddings.py`](../backend/embeddings.py) (`GeminiEmbeddingProvider.embed_texts`) called from `backend/document_routes.py` | Admin document upload (`POST /api/admin/documents/upload`) or re-index (`POST /api/admin/documents/{id}/reindex`) | Extracted plain-text chunks (`chunk_size=500`, `chunk_overlap=100`) of uploaded PDF/DOCX/TXT documents | `https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:batchEmbedContents` | **Depends on `EMBEDDING_PROVIDER`** |

### Gated Memory Flows (`MEMORY_*` Flags — Currently `false`, MUST Remain `false`)

| Data Flow | Source Module & Flag | Trigger Condition | Data Transmitted Externally | Current Status |
|---|---|---|---|---|
| **Turn-Level Memory Classification** | [`backend/memory_classifier.py`](../backend/memory_classifier.py) (`MEMORY_ENABLED=true` AND `MEMORY_CLASSIFIER_USE_LLM=true`) | Non-greeting employee chat turns not caught by local secret/injection pre-filters | Current employee message + bounded summary of active tenant temporary items | **Disabled (`false`)** |
| **Memory Context in Gemini Prompt** | [`backend/rag_answer.py`](../backend/rag_answer.py) / [`backend/llm_provider.py`](../backend/llm_provider.py) (`MEMORY_ENABLED=true` AND `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=true`) | Leave-readiness or personal-planning questions calling `GeminiProvider` (direct profile recall answers locally without Gemini) | Retrieved `<personal_memory>` and `<temporary_memory>` items + leave schedule comparison | **Disabled (`false`)** |
| **Legacy Mem0 OSS Extraction/Embedder** | [`backend/memory_service.py`](../backend/memory_service.py) (`Mem0EmployeeMemoryService`) | Superseded legacy path if configured instead of Phase 38 local memory service | Chat turn facts + Mem0 Gemini embeddings | **Disabled (`false`)** |

### External Infrastructure (Non-Gemini)
- **Neon PostgreSQL Control Plane & Tenant DBs:** Store user emails, Argon2id password hashes, encrypted tenant URIs, TOTP encrypted secrets, documents/chunks/blobs, and employee chat/memory records inside TLS-enforced Neon databases (`PGSSLMODE=require`).
- **Neon Management API (`NEON_API_BASE_URL`):** HTTPS-only provisioning (`TenantProvisioningService`) and explicit offboarding deletion; no chat or employee prompt contents sent.

---

## 3. Privacy & Compliance Gaps Blocking Real Data Use

1. **Unverified GCP Project Ownership & Billing Status:** As noted in Phase 48/50 governance logs, ownership of the configured Production `GEMINI_API_KEY` (`warpdrive-service-desk` vs `WarpDrive assistant` Google Cloud project) and whether the project uses unpaid AI Studio Free-tier vs paid Cloud Billing / Workspace terms has **not been verified in Google Cloud Console**.
2. **Free-Tier Data Usage Terms Risk:** Unpaid Google AI Studio Free-tier keys may be subject to human review / model improvement logging under standard consumer API terms, making transmission of real PII, HR matters, health symptoms, or confidential company documents inappropriate.
3. **Uncontrolled Employee Inputs in Normal Chat:** Even with `MEMORY_*=false`, employees can type personal or sensitive statements into `/api/chat/ask`, which are sent to `GeminiProvider.generate_answer` alongside same-conversation history.
4. **No Approved Retention Schedule / DPA Sign-Off:** Data processing terms (DPA) with upstream vendors (Google Gemini, Render, Vercel, Neon) have not been formally reviewed/signed for real corporate data.

---

## 4. Mandatory Conditions Before Processing Real Employee or Confidential Data

Do **not** ingest confidential company documents or onboard real employees until **all** conditions below are completed and recorded:

1. **GCP Billing & DPA Verification:** Verify in `console.cloud.google.com` which GCP project owns `GEMINI_API_KEY`, confirm **Paid tier / Cloud Billing** + applicable **Google Data Processing Addendum (zero-data-retention / no-training guarantee)** is active, and verify sufficient RPM/TPM quota headroom.
2. **Privacy Notice & Acceptable-Use Banner:** Notify users before enabling real-employee pilots which external sub-processors receive chat queries and documents.
3. **Written Governance Sign-Off:** Record explicit owner sign-off for:
   - Confidential document upload + Gemini chat/embedding (`LLM_PROVIDER=gemini`, `EMBEDDING_PROVIDER=gemini`).
   - Separately, any future re-enablement of `MEMORY_ENABLED`, `MEMORY_CLASSIFIER_USE_LLM`, or `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM` (all remain `false` now).
4. **Independent Security Assessment:** Complete external penetration testing per [PHASE52_PENETRATION_TESTING_SCOPE.md](PHASE52_PENETRATION_TESTING_SCOPE.md).
