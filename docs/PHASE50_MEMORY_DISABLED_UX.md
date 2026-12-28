# Phase 50 — Memory-Disabled UX & Application Regression Hardening

## Summary
When `MEMORY_ENABLED=false` (with `MEMORY_CLASSIFIER_USE_LLM=false` and `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=false`), the backend `/api/memories` endpoints fail closed with HTTP `503` (`"Employee memory feature is temporarily disabled."`).

This update hardens the Employee Portal's **My Memory** section (`frontend/src/pages/EmployeeChatPage.tsx` and `frontend/src/services/memoryService.ts`) so that:
1. HTTP `503` responses with `"disabled"` details (`isMemoryDisabledError`) are handled without automatic React Query retries (`retry` disabled for `503`, `401`, `403`, `404`) and without repeat invalidations/fetches during the session.
2. The **My Memory** dialog hides memory-management controls (`Save a permanent memory` form, `Save memory`, `Delete`, and `Retry`) while the feature is disabled and shows a clear status notice: *"Employee memory is temporarily disabled"*.
3. Transient non-disabled `503` errors (such as temporary tenant DB unavailability) still hide the save form while errored, avoid automatic retry loops, and offer an accurate manual **Retry** action.
4. Normal chat, conversation history, document upload, RAG retrieval, citations, authentication, and Admin Portal workflows remain completely unaffected.

---

## Approval Conditions Required Before Re-Enabling Employee Memory or External Gemini Processing

All three memory flags (`MEMORY_ENABLED`, `MEMORY_CLASSIFIER_USE_LLM`, `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM`) **must remain `false` in Production** until **all** of the following approvals and checks are explicitly satisfied:

1. **Explicit Scope & Governance Approval:**
   - **Local-only memory (`MEMORY_ENABLED=true`, classifier/external-LLM flags `false`):** Written approval from project/product owner authorizing persistent tenant-local profile/task storage in employee Neon databases while keeping memory context withheld from Gemini prompts.
   - **External Gemini processing (`MEMORY_CLASSIFIER_USE_LLM=true` and/or `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM=true`):** Explicit data-processing approval confirming that ordinary employee chat turns and/or retrieved personal employee memories may be transmitted to Google's Gemini API (`LLM_PROVIDER=gemini`).
2. **Google Cloud Project & Gemini Quota / Billing Verification:**
   - Sign into Google Cloud Console (`console.cloud.google.com`) and verify which GCP project owns the Production `GEMINI_API_KEY` (resolving the Phase 48 `warpdrive-service-desk` vs `WarpDrive assistant` attribution).
   - Confirm `Gemini 3.5 Flash Lite` RPM headroom does not saturate Free-tier limits (`16 / 15` RPM observed under `MEMORY_CLASSIFIER_USE_LLM=true`), as LLM-based classification doubles per-chat Gemini calls on ordinary turns.
3. **Pre-Enable Automated & Preview Smoke Verification:**
   - CI `production-quality-gate` and `live-neon-sandbox` remain green, including memory isolation, secret-rejection (`422`), 30-day temporary expiry cleanup, and memory-disabled regression tests.
   - Synthetic Preview verification confirms zero `503`/RPM saturation errors before promoting the config change to Production.
