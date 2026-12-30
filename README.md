# WarpDrive Assistant

**An AI-powered organizational knowledge assistant built with Retrieval-Augmented Generation (RAG), Gemini, and TinyLM experimentation.**

## Overview

WarpDrive Assistant is a learning-focused AI application designed to help employees retrieve information from organizational documents through natural-language conversations.

The application combines document ingestion, semantic search, vector retrieval, and LLM-powered answer generation to provide context-grounded responses with citations.

This repository also contains TinyLM, an experimental decoder-only Transformer language model developed and trained from scratch.

## Key Features

### Employee Portal
- Secure employee authentication.
- AI-powered conversational interface.
- Context-grounded answers with document citations.
- Conversation history.
- Message feedback.

### Admin Dashboard
- Admin authentication and role-based access.
- Employee approval and activation workflow.
- Document upload, replacement, re-indexing, and deletion.
- Conversation and feedback monitoring.
- Usage analytics and dashboard statistics.

### AI and RAG
- PDF, DOCX, and TXT document ingestion.
- Text extraction and chunking.
- Gemini-based embeddings.
- PostgreSQL vector retrieval using pgvector.
- Context-grounded response generation.
- Citation handling and insufficient-evidence safeguards.
- Experimental TinyLM model provider.

## Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React, TypeScript 7.1.2, Vite |
| Styling | Tailwind CSS 4.3.5, PostCSS |
| Backend | Python, FastAPI 0.169.1 |
| Database | PostgreSQL, Neon |
| Vector Search | pgvector |
| AI Generation | Google Gemini API |
| Embeddings | Google Gemini Embedding API |
| ORM and Migrations | SQLAlchemy, Alembic |
| Authentication | JWT, Argon2id |
| Testing | Pytest, Vitest |

## Architecture

```text
             Employee / Admin
                    |
                    v
          React + TypeScript UI
                    |
                    v
              FastAPI Backend
                    |
          +---------+----------+
          |         |          |
          v         v          v
       Auth      RAG Engine   Admin APIs
          |         |
          |         v
          |    Vector Retrieval
          |         |
          |         v
          |    Neon PostgreSQL
          |       + pgvector
          |         |
          |         v
          |    Retrieved Context
          |         |
          |         v
          |    Gemini API
          |         |
          +---------+
                    |
                    v
           Grounded AI Response
                    |
                    v
              Employee UI
```

## TinyLM Experiment

TinyLM is an experimental decoder-only Transformer language model developed from scratch using Python and PyTorch.

Project characteristics:
- Trained on a subset of TinyStories.
- BPE tokenizer with a vocabulary size of 512.
- CPU-based training and inference.
- Approximately 940,800 model parameters.
- Experimental text generation and evaluation.

TinyLM is retained as a learning and experimentation component. It is not the primary answer-generation model for WarpDrive Assistant.

## Project Structure

```text
TinyLM/
├── alembic/             # Database migrations
├── backend/             # FastAPI backend
├── configs/             # Model and application configurations
├── data/                # Dataset utilities and local data
├── experiments/         # Experiment and implementation reports
├── frontend/            # React frontend
├── generation/          # Text generation and inference
├── model/               # Transformer architecture
├── tokenizer/           # Tokenizer implementations
├── training/            # Model training pipeline
├── tests/               # Backend and model tests
├── checkpoints/         # Local model checkpoints (not tracked)
├── requirements.txt     # Python dependencies
├── alembic.ini          # Database migration configuration
└── README.md
```

## Local Development

### Prerequisites

- Python 3.12
- Node.js and npm
- Git
- PostgreSQL-compatible database for integrated application testing
- Google Gemini API key for Gemini-powered functionality

### Backend Setup

Clone the repository and navigate to the project:

```bash
git clone https://github.com/sriharan45/warpdrive-assistant.git
cd warpdrive-assistant
```

Create and activate a virtual environment on Windows:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

Install Python dependencies:

```powershell
pip install -r requirements.txt
```

Configure environment variables locally using a `.env` file. Refer to the required configuration names in the backend configuration and project documentation.

Never commit `.env` files, API keys, passwords, or database credentials.

### Frontend Setup

```powershell
cd frontend
npm install
npm run dev
```

For a production build:

```powershell
npm run build
```

Refer to the backend application configuration for the correct local API startup and database migration commands.

## Testing

The project includes:
- Python backend and API tests.
- Authentication and authorization tests.
- Document ingestion and RAG tests.
- Database storage tests.
- Frontend component tests.
- Frontend production build verification.

The Phase 41 production quality gate compiles the backend and runs the authentication/security and production reliability regression suites on pull requests to `master` and pushes to `master`. See [Phase 41 deployment governance](docs/PHASE41_PRODUCTION_GOVERNANCE.md).

Historical test reports are snapshots of the tests executed at the time; they are not a guarantee of future builds or deployments.

## Deployment Status

The provider state below was rechecked on **2026-12-29**. A healthy deployment does not by itself mean that all human acceptance checks are complete.

- **Backend / Render Production:** [Production API](https://warpdrive-assistant.onrender.com). Service `warpdrive-assistant` deploys from `master`, remains on the Free plan, and uses `/health/live`. The latest Render deployment, `dep-dcpl8v49v7es73f2j3ug`, is **Live** on current master `5c1c0b2414db061ae86e0d6bcf2aecc2a708cca0` (Phase 83). The replacement instance completed startup and Render logs show `/health/live` returning HTTP 200.
- **Admin portal / Vercel:** [Admin Production Portal](https://warpdrive-assistant-frontend.vercel.app). Production deployment `dpl_FHSDRCMhcBrHgeUtnhvP4YZqCPWT` is **READY** on application-code commit `360830d82df3575d95d45cb3bb75bc8e50494b9d`.
- **Employee portal / Vercel:** [Employee Production Portal](https://warpdrive-assistant-web.vercel.app). Production deployment `dpl_H6rfN2AZNrGs2ASuoPJgZZS2qD5S` is **READY** on the same application-code commit.
- **Frontend verification:** Both canonical Production aliases and their CSS assets returned HTTP 200 in the 2026-12-28 release smoke check; the 2026-12-29 Vercel API read-back still reports both deployments **READY**. The CSS includes the expected Tailwind semantic background/foreground utilities and class-based dark-mode rules.
- **Code versus documentation revisions:** Phase 76 (`945237e`) remains the latest backend *runtime application-code* release; Phases 77–83 changed release documentation and synthetic regression tests, not runtime code. The Phase 76 runtime hardening handles SQLAlchemy failures during rate-limiter provider lookup, Session acquisition, and Session cleanup. Phases 78–83 add synthetic tests for employee email check, activation, employee memory, Admin MFA, rollback, commit, and flush failures. Render currently deploys master tip Phase 83 (`5c1c0b2`), which carries the same Phase 76 runtime source plus the later tests/docs. Phase 68 (`360830d`) remains the latest Vercel Admin/Employee frontend release; both frontend Production deployments remain READY on that SHA.
- **Data architecture:** Neon PostgreSQL hosts the control plane and physically separate employee tenant databases. Automated and Preview acceptance work must continue to use synthetic identities and data.
- **Production memory:** Employee memory remains explicitly disabled (`MEMORY_ENABLED=false`); do not enable it without a separate privacy, retention, and product-acceptance decision.
- **Preview access:** Vercel Authentication protects Preview deployments. The separate Render Preview service (`warpdrive-assistant-preview`) is on `master` with Auto-Deploy disabled; its last Live deployment remains Phase 56 commit `1f235199`. Its environment key inventory includes `DATABASE_URL`, `NEON_API_KEY`, and `GEMINI_API_KEY`, but values are hidden, so the actual `DATABASE_URL` target has not been independently verified as Preview-only. Do not manually deploy or run provisioning tests until an authorized operator confirms in the Render Dashboard that it points to the dedicated Preview Neon branch/database. Production aliases are publicly reachable, while application-level Admin/Employee authentication protects privileged routes and APIs.

Operational release controls and recovery evidence are documented in:
- [Phase 40 backup and restore verification](docs/PHASE40_BACKUP_RESTORE_VERIFICATION.md).
- [Phase 41 production deployment governance](docs/PHASE41_PRODUCTION_GOVERNANCE.md).
- [Phase 69 release evidence and readiness tracker](PHASE69_RELEASE_EVIDENCE_AND_READINESS_TRACKER.md).
- [Phase 70 acceptance backlog reconciliation](PHASE70_ACCEPTANCE_BACKLOG_RECONCILIATION.md).
- [Phase 71 deployment truth and release handover](PHASE71_DEPLOYMENT_TRUTH_AND_RELEASE_HANDOVER.md).
- [Phase 72 rate-limiter outage regression](PHASE72_RATE_LIMITER_OUTAGE_REGRESSION.md).
- [Phase 73 acceptance backlog refresh](PHASE73_ACCEPTANCE_BACKLOG_REFRESH.md).
- [Phase 74 rate-limiter acquisition failure hardening](PHASE74_RATE_LIMITER_ACQUISITION_FAILURES.md).
- [Phase 75 backend/frontend release split](PHASE75_BACKEND_FRONTEND_RELEASE_SPLIT.md).
- [Phase 76 rate-limiter session cleanup failure handling](PHASE76_RATE_LIMITER_SESSION_CLOSE.md).
- [Phase 77 backend release handover refresh](PHASE77_BACKEND_RELEASE_HANDOVER.md).
- [Phase 78 rate-limiter consumer-route regression](PHASE78_RATE_LIMITER_CONSUMER_COVERAGE.md).
- [Phase 79 MFA rate-limiter outage regression](PHASE79_MFA_RATE_LIMITER_OUTAGE.md).
- [Phase 80 rate-limiter rollback failure regression](PHASE80_RATE_LIMITER_ROLLBACK_FAILURE.md).
- [Phase 81 rate-limiter transaction commit failure regression](PHASE81_RATE_LIMITER_COMMIT_FAILURE.md).
- [Phase 82 release and acceptance synchronization](PHASE82_RELEASE_ACCEPTANCE_SYNC.md).
- [Phase 83 rate-limiter flush failure regression](PHASE83_RATE_LIMITER_FLUSH_FAILURE.md).
- [Phase 85 refresh-token database failure handling](PHASE85_REFRESH_TOKEN_DB_FAILURES.md).
- [Phase 86 refresh-token rollback failure regression](PHASE86_REFRESH_ROLLBACK_FAILURE.md).
- [Phase 87 logout database failure handling](PHASE87_LOGOUT_DB_FAILURES.md).
- [Phase 84 Phase 83 release evidence synchronization](PHASE84_PHASE83_RELEASE_SYNC.md).

### Outstanding acceptance items

1. **Existing Employee pilot:** An authorized existing employee still needs to sign in with their own credentials, complete a first document-grounded/chat interaction, and sign out. Do not ask for or store their password, and do not create a Production account just for this test.
2. **Live cross-tenant negative probe:** Automated cross-employee isolation coverage and Preview checks exist. A separate live Production API probe remains optional and unperformed until there is an authorized, non-invasive test plan.
3. **Temporary-memory expiry:** The previously recorded Production temporary-memory row expires at **2027-01-20 19:11:40 IST**. Actual post-expiry cleanup has not yet been verified; recheck only after that time, and only if the row still exists and access is authorized.
4. **Portable encrypted database dumps:** Deferred by project decision for this synthetic-data learning/demo stage. Provider-side Neon snapshots and isolated restore checks remain the interim recovery posture; never store unencrypted dumps.

Hosting remains within the existing free-tier / ₹0 recurring-cost constraint. No paid plan, monitoring add-on, backup schedule, or infrastructure change is implied by this status summary.

## Security and Data

- Keep API keys and credentials in local environment variables.
- Do not commit `.env` files.
- Do not upload confidential organizational documents to the learning demo.
- Use synthetic demonstration data.
- Review third-party AI provider data policies before submitting sensitive information.

## Project Purpose

This project is developed as a personal learning and engineering exercise to explore:

- Large Language Models and AI applications.
- Retrieval-Augmented Generation.
- Backend API development.
- Frontend engineering.
- Authentication and authorization.
- Vector databases and semantic search.
- Model training and experimentation.
- Software testing and deployment.

## License

No open-source license has been assigned yet. All rights remain with the project author unless a license is added.

- Phase 88: Admin MFA transaction commits fail closed with sanitized service-unavailable responses; rotated refresh cookies are emitted only after successful commit.

- Phase 89: Invitation creation, revocation, and acceptance use guarded authentication transaction commits; provisioning dispatcher wake occurs only after successful acceptance commit.

- Phase 90: invitation delivery is committed to an encrypted durable outbox; a bounded worker retries transient provider failures and clears encrypted token material after delivery or invalidation.

- Phase 91: invitation delivery provider calls run outside database sessions; stale workers cannot overwrite a recovered delivery lease.

- Phase 92: invitation outbox tokens use a purpose-separated AES-GCM key derivation; legacy v1 tokens remain decryptable during pending-job compatibility.


- Phase 93: invitation delivery messages carry a stable invitation-scoped idempotency key across retries; external providers can forward it to suppress duplicate sends where supported. At-least-once semantics remain.


- Phase 94: invitation worker state commits fail closed with rollback attempts; failed claims never invoke the provider and failed outcome commits remain recoverable through lease handling.


- Phase 95: invitation outbox SQLAlchemy failures are isolated per candidate so one failed job does not abort the rest of the bounded delivery batch.


- Phase 96: invitation delivery worker shutdown retains a live thread reference when bounded join times out, preventing a subsequent start from creating a duplicate worker. Synthetic regression verifies timeout, no duplicate start, and eventual cleanup. No Production/Preview operation or configuration change.


- Phase 97: invitation dispatcher start/stop transitions are serialized with a lifecycle lock. Concurrent start callers cannot create duplicate worker loops; timed-out shutdown continues to retain the live worker reference. Synthetic concurrency and shutdown-timeout regressions cover both protections. No Production/Preview operations or configuration changes.


- Phase 98: invitation dispatcher wakeups use a condition-backed generation counter, preserving notifications that arrive during active delivery batches and coalescing repeated signals safely. Synthetic regression verifies a wake during a blocked tick triggers the next poll promptly. No Production/Preview operations or configuration changes.

- Phase 99: invitation outbox processing pauses safely when the encryption key is absent or empty; pending jobs are not claimed, provider calls are not made, and retry budgets are preserved until configuration is restored. Synthetic regression covers the no-key case. No Production/Preview operations or configuration changes.

- Phase 100: synthetic regression verifies expired invitations are never delivered; the worker clears encrypted token material and leaves no retry or lease for inactive invitations. No Production/Preview operations or configuration changes.

- Phase 101: synthetic SQLite regression verifies a provider failure at the configured retry ceiling clears encrypted invitation-token material, schedules no retry or lease, and is not claimed again. No Production/Preview operations or configuration changes.


## Final security audit

- Added synthetic regression coverage proving rate-limiter database and rollback exception details are excluded from API responses and application logs; only exception class names are logged. No Production/Preview operations or configuration changes.

- Phase 102: synthetic SQLite regression verifies invitation provider exception messages containing sensitive markers are neither persisted in outbox error fields nor written to application logs; only the exception class is retained, while retryable jobs keep their encrypted token and retry schedule. No Production/Preview operations or configuration changes.
