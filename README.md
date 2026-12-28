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

The application is deployed for controlled production use:

- **Backend:** Render Web Service `warpdrive-assistant` — [Production API](https://warpdrive-assistant.onrender.com).
- **Frontends:** two Vercel Vite projects serve the Admin and Employee portals: `warpdrive-assistant-frontend` and `warpdrive-assistant-web`.
- **Frontend production deployments:** both projects have successful production deployments on frontend commit `4715da7832d1e5f9f95a1510cef742f91b1bc06d`.
- **Frontend access policy:** Vercel Authentication protects Preview deployments; Production aliases are publicly reachable. Application-level Admin/Employee authentication remains required for protected routes and APIs.
- **Database:** Neon PostgreSQL, with a central control-plane database and physically separate employee tenant projects.
- **Production backend code:** Render is live on Phase 41 merge commit `8afa65720eb3d0faa1f38fda12cd8aa9f5389098` (2026-12-18).
- **Authentication:** Admin and Employee login, logout, and session restoration after browser refresh were manually verified before the Phase 41 documentation/workflow-only release on 2026-12-18.

Operational release controls and recovery evidence are documented in:
- [Phase 40 backup and restore verification](docs/PHASE40_BACKUP_RESTORE_VERIFICATION.md).
- [Phase 41 production deployment governance](docs/PHASE41_PRODUCTION_GOVERNANCE.md).

Provider-side Neon snapshots for the three production databases have been restored and verified in isolated branches. Portable encrypted database dumps are deferred while the project remains a synthetic-data learning demo.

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
