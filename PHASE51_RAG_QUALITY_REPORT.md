# Phase 51 — RAG Retrieval Quality & Answer Accuracy

**Date:** 2026-12-28  
**Repository:** `sriharan45/warpdrive-assistant`  
**Base commit:** `678f19c5d7263928356fac11f10b716840ecd783`  
**Implementation commit:** `0b304f1509dfef880099099bba7961645f0c5b28`  
**Branch:** `feature/phase51-rag-retrieval-quality`  
**Pull request:** [#24](https://github.com/sriharan45/warpdrive-assistant/pull/24)

## Executive summary

Phase 51 improves intent-aware retrieval for company-policy questions, strengthens citation/claim grounding, reduces duplicate context, and adds an offline evaluation corpus. The short PTO query `PTO days?` now retrieves its matching synthetic PTO-policy chunk first. The implementation retains the existing retrieval similarity thresholds and makes one embedding query per normal chat question.

## Changes

### 1. Intent-aware query enrichment

Replaced unconditional leave-policy expansion with `_classify_leave_query_intents()` and `_enrich_leave_policy_query_with_meta()`.

The classifier distinguishes:
- Leave balance and entitlement.
- Leave application and submission.
- Advance notice and approval.
- Sick leave and unplanned-absence reporting.
- Attendance hours and weekly holidays.
- General non-leave policy questions.

Short PTO/balance questions and unrelated policy questions stay concise. Application, notice/approval, and sick-reporting queries receive only their relevant supporting terms. Follow-up contextualization is preserved without carrying a previous topic into a new question.

The implementation retains:
- One `embed_query()` call per normal question.
- `rag_min_similarity = 0.15` and `rag_semantic_min_similarity = 0.58` defaults.
- Existing Gemini model and embedding dimensions.

### 2. Citation and claim grounding

- Added multi-clause citation support so compound answers can retain supporting chunks for both quantitative and procedural clauses.
- Added recognition of suffix currency formats such as `75 USD`, alongside `$75`, `₹75`, and `Rs. 75`.
- Kept unsupported-claim handling and existing prompt-injection safeguards in place.

### 3. Duplicate context reduction

Normalized trailing punctuation during chunk deduplication and added removal of strict verbatim subset copies of at least 40 characters. Adjacent overlapping chunks with distinct content remain eligible.

### 4. Offline evaluation and regression coverage

Added `tests/test_phase51_rag_evaluation.py` with a synthetic corpus covering seven policy domains: PTO/sick leave, attendance, work-from-home, expenses, onboarding, IT security, and unsupported questions.

The suite covers intent classification, follow-up behavior, short PTO retrieval, embedding-call count, citation/currency grounding, duplicate handling, and unsupported-question refusal. It does not call the live Gemini API.

## Evaluation results

The benchmark contains 11 supported queries and 2 unsupported queries. Recall@K and MRR are computed over the configured retrieval candidates (K=5 for ordinary questions and K=8 for intents that need multi-clause evidence).

| Evaluation provider | Recall@K | MRR | Citation accuracy | Unsupported refusal |
|---|---:|---:|---:|---:|
| Deterministic hash — before Phase 51 | 81.82% (9/11) | 0.6970 | Baseline not recorded | — |
| Deterministic hash — after Phase 51 | 90.91% (10/11) | 0.9091 | 90.91% (10/11) | 100% (2/2) |
| Controlled semantic mock — after Phase 51 | 100% (11/11) | 1.0000 | 100% (11/11) | 100% (2/2) |

For the shortest query, `PTO days?`, deterministic-hash similarity to the matching PTO chunk improved from **0.0673 to 0.4668**, moving the PTO chunk to rank 1.

### Interpretation and limitations

- The deterministic hash embedder is a lexical feature-hashing baseline; it does not model semantic synonyms. Its remaining missed case was a synonym-heavy IT-security query about password length and VPN rules.
- The controlled semantic embedder is a local test double, not Gemini. Its perfect score validates the controlled test scenario only; it is not evidence of real Gemini production accuracy.
- No live Gemini benchmark was run. A separately approved, privacy-reviewed semantic evaluation is still needed before making claims about live model retrieval quality.
- The evaluation corpus is synthetic and must not be interpreted as validating the contents or correctness of actual company policies.

## Verification

Reported final-edit verification:

| Check | Result |
|---|---:|
| Phase 51 + CI-quality-gate backend tests | 51 passed |
| Extended Phase 21–37 backend tests | 81 passed |
| Extended backend subtests | 11 passed |
| Frontend Vitest | 12 passed |
| TypeScript `tsc -b` | Passed |
| Vite production build | Passed |
| Python `compileall` | Passed |
| GitHub Actions PR workflows | Both succeeded |
| Render Preview deployment | Live on implementation commit |
| Render Preview `/health/live` | HTTP 200 / alive |
| Render Preview `/health/ready` | HTTP 200 / ready |

The known pre-existing regression in `tests/test_phase23_rag_chat.py::test_02_provider_errors_rate_limit_timeout_and_missing_key_handled_safely` is now resolved: the short PTO query retrieves relevant evidence, allowing the test to exercise the missing-provider response path. No assertion was skipped or weakened.

## Deployment and privacy controls

- PR #24 targets `master`; its implementation commit is `0b304f1509dfef880099099bba7961645f0c5b28`.
- Render Preview ran the Phase 51 branch and was reported healthy.
- Production remained on Phase 50 commit `678f19c5d7263928356fac11f10b716840ecd783` during Phase 51 verification.
- The three employee-memory controls were reported as `false`: `MEMORY_ENABLED`, `MEMORY_CLASSIFIER_USE_LLM`, and `MEMORY_CONTEXT_ALLOW_EXTERNAL_LLM`.
- No Production database records were modified, no Production documents were reindexed, and no Production environment variables were changed for Phase 51.
- No Vercel Preview deployments were created because the PR changed backend and test files only.

## Phase 51 outcome

**Implementation, offline evaluation, automated regression checks, PR creation, and Render Preview verification completed.** The Phase 51 changes are ready for merge review. Merging does not itself authorize enabling employee memory or sending employee memory content to an external LLM; those controls remain disabled pending the required privacy and governance decisions.
