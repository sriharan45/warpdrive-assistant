# Phase 62 — pgvector 0.5.1 Compatibility Update

**Status:** Dependency constraint update prepared on an isolated branch; PR validation pending.

## Change

- Raise the minimum pgvector Python package version from 0.3.0 to 0.5.1 in both `requirements.txt` and `requirements-render.txt`.
- Preserve the existing upper bound `<1.0.0`, Python and SQLAlchemy constraints, and the UTF-8 BOM in `requirements-render.txt`.
- No code, migration, HNSW index, vector dimension, embedding model, or Neon setting is changed.

## Compatibility review

- pgvector-python 0.5.1 was published on October 9, 2026. Its supported Python floor is 3.10; this project runs Python 3.12. <https://pypi.org/project/pgvector/0.5.1/>
- pgvector 0.5.0 dropped support for SQLAlchemy versions below 2. The project already requires SQLAlchemy 2.0 or newer. <https://github.com/pgvector/pgvector-python/blob/master/CHANGELOG.md>
- The release changed SQLAlchemy/Django vector result values to Python lists. The current retrieval fallback explicitly normalizes values with `list(chunk.embedding)`, which accepts either a list or an iterable vector object. The Postgres query path continues to use SQLAlchemy's `Vector(...).cosine_distance(...)` expression.
- 0.5.1 contains targeted fixes for SciPy sparse arrays and the Bit constructor; no migration of stored vectors is involved.

## Validation

The normal PR checks will exercise backend model/retrieval tests, tenant/memory regressions, full product quality, dependency audits, CodeQL, and reliability/auth workflows as applicable. Live Neon access is not required for this package constraint change.

## Scope and safety

Only the two dependency requirement files and this report are changed. No application source, schema, Production/Preview database, vector data, user data, secrets, environment variables, privacy flags, deployments, or paid services are changed.
