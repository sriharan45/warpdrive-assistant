# Level 1 — Multi-intent RAG retrieval baseline and implementation contract

## Status

Level 1 is now the active engineering track. This document records the verified baseline and the acceptance contract before changing retrieval behavior.

## Verified baseline

- `run_rag_answer_pipeline()` builds one retrieval query from the user question and recent history, then calls `VectorRetriever.retrieve()` once.
- `_build_retrieval_query()` enriches short referential follow-ups with the prior user turn.
- `_classify_leave_query_intents()` and `_enrich_leave_policy_query_with_meta()` provide specialised leave-policy intent classification and query enrichment. This is not general-purpose multi-intent decomposition.
- `VectorRetriever.retrieve()` supports indexed-document filtering and metadata filters, returns a single ranked candidate list, and has PostgreSQL pgvector and SQLite test paths.
- `build_rag_context()` safely escapes untrusted document content, deduplicates chunks, caps context size, and builds citations.
- The current answer pipeline does not independently retrieve and preserve evidence for multiple general question intents.

## Level 1 scope

Implement deterministic, local multi-intent decomposition and targeted retrieval in Python. Do not add a new model call, paid service, external orchestration, graph database, or GraphQL layer.

1. Detect clearly independent clauses or requests conservatively; retain the original query when ambiguity is high.
2. Keep decomposition bounded (maximum three subqueries) and preserve the original user question for answer generation.
3. Retrieve a bounded candidate set for each subquery using the existing embedding provider and indexed-document filters.
4. Merge candidates deterministically, deduplicate by chunk identity, and retain source metadata and similarity scores.
5. Build one evidence context and citation set under existing context limits.
6. Never lower evidence thresholds, invent subqueries, or treat personal memory as company-policy evidence.
7. Record per-intent retrieval diagnostics without logging raw employee question text or document content.

## Acceptance tests

- Single-intent question remains a single retrieval call with unchanged query behavior.
- Two- and three-intent questions retrieve evidence for each independent clause.
- Ambiguous conjunctions, quoted text, and prompt-injection-like text are not split into unsafe or misleading subqueries.
- Duplicate chunks across subqueries appear once in context/citations.
- Stable ordering is maintained for equal scores.
- One failed subquery does not silently erase successful evidence; errors are surfaced in diagnostics and safe behavior is tested.
- Context character and chunk caps remain enforced.
- Citation selection remains grounded in included chunks.
- Existing leave-intent enrichment and follow-up query behavior remain regression-tested.

## Evaluation set

Use synthetic-only questions with explicit expected evidence IDs. Include:
- Two policy topics in one question.
- Three independent requests in one question.
- Same topic phrased with two conditions.
- Follow-up pronouns resolved by history.
- Ambiguous "and" sentence that should remain intact.
- Unanswerable second intent where the answer must clearly distinguish supported from missing evidence.

## Explicit non-goals

Level 1 does not include graph memory, entity relationship traversal, graph databases, new paid APIs, extra Gemini calls, automatic company-document ingestion, or production/Preview deployments.
