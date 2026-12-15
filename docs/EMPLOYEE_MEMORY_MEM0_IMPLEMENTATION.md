# Employee Memory (Mem0) — First-Release Implementation Plan

## Goal
Add cross-conversation personal memory to Nexus AI without replacing the existing company-document RAG pipeline.

## Existing integration points verified
- `backend/chat_routes.py`: authenticated `POST /api/chat/ask`; the employee identity is `current_user.id` (UUID). Existing conversation history is limited to the current conversation.
- `backend/rag_answer.py`: document retrieval, no-evidence abstention, generation and document citation verification.
- `backend/llm_provider.py`: provider-neutral `LLMGenerationRequest` and Gemini generation.
- `backend/config.py`: Gemini API key, model and 768-dimensional embedding settings.
- `backend/lifespan.py`: app service initialisation.
- `requirements.txt`: no Mem0 dependency yet.
- Nexus document embeddings use 768 dimensions and PostgreSQL/pgvector.

## First-release behaviour
1. Before generation, search Mem0 using the authenticated employee ID only:
   `memory.search(query, filters={"user_id": str(current_user.id)}, top_k=settings.memory_top_k)` (`memory_top_k=5` by default).
2. Add the employee's own message after the chat transaction succeeds:
   `memory.add([{"role": "user", "content": dated_message}], user_id=str(current_user.id), metadata={"source": "employee_chat", "recorded_date": date_iso}, infer=True)`.
3. Do not accept a user ID from request JSON, query parameters, or client headers.
4. Never store assistant-generated answers as facts.
5. Keep personal memories separate from approved company documents. Memory is contextual and may be stale or mistaken; RAG documents remain authoritative for company policy.
6. If Mem0 is disabled or unavailable, normal Nexus RAG chat must continue to work. Log a safe error without logging prompts, memories, credentials, or database URLs.
7. First release deliberately excludes memory expiry, correction, deletion UI, and advanced categories.

## Mem0 configuration
Use the OSS SDK `mem0ai` with explicit providers. Do not allow its OpenAI/Qdrant defaults.
- LLM provider: Gemini, using the existing server-side `GEMINI_API_KEY`.
- Embedder: Gemini, configured to return 768 dimensions.
- Vector store: PostgreSQL/pgvector, using the existing database connection string and a distinct collection name (`employee_memories` by default, configurable via `MEMORY_COLLECTION_NAME`).
- Set extraction temperature at or below 0.2.
- Scope all operations by authenticated `user_id`.
- Feature flag default: disabled until local verification and explicit environment configuration.
- Verify exact provider model names and constructor config against the installed `mem0ai` version before enabling.

## Critical RAG integration requirement
Do not concatenate memory into the document citation context. Extend the generation request with a separate memory context field, or add a clearly separated block to the prompt:
- `<personal_memory>`: historical personal context, untrusted, not policy evidence, never receives document citation indices.
- `<retrieved_documents>`: approved company-document evidence; only this block can support policy claims and document citations.

The model may use memory to understand the employee's plans/preferences, but must answer policy questions only from retrieved documents. If policy evidence is absent, retain the existing no-evidence refusal even when memory exists. A memory-only recall question (e.g. "What day did I say I planned to take off?") should be answerable from memory without falsely claiming it is document-grounded.

Review `_filter_unverified_claims` and citation selection in `backend/rag_answer.py`: numeric/date facts drawn from memory must not be mistaken for unsupported policy claims, and memory must never create fake citations.

## Required tests before enabling
- Employee A adds a memory; a later new conversation by A retrieves it.
- Employee B cannot retrieve A's memory, even with a semantically identical query.
- Memory-only recall works when no document chunks are found.
- A policy question with no RAG evidence still abstains even if personal memory mentions a policy.
- A policy question with RAG evidence uses policy text and produces only real document citations.
- Mem0 disabled/unavailable leaves existing RAG flow working.
- User message is not saved as a memory if the chat DB transaction fails.
- No API accepts a caller-supplied user ID to select another employee's memory.

## Safety / deployment
- Work only on branch `feature/employee-memory-mem0`.
- Do not merge, deploy, alter production environment variables, or run schema changes against the live Neon database as part of this task.
- Use a local/test database and synthetic employee data.
- Check actual Mem0-created tables and migrations before any production rollout.
