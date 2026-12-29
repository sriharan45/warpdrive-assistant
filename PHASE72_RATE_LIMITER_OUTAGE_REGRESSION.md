# Phase 72 — Distributed Rate-Limiter Database Outage Regression

**Scope:** Automated regression hardening for the existing Phase 52 distributed security rate limiters. No application runtime behaviour, Production configuration, database schema, or secrets are changed.

## Problem identified

The Phase 52 security test contained a placeholder no-op around a SQLAlchemy failure and then only tested a limiter with no session factory configured. That covered the unconfigured/fail-closed branch, but did not execute the actual SQLAlchemyError handling path in the database-backed rate-limiter transaction.

## Changes

- Replace the no-op placeholder with a deterministic failing-session test double whose query raises SQLAlchemyError.
- Exercise the chat request limiter and login failed-attempt limiter through their HTTP routes.
- Assert both endpoints return sanitized HTTP 503 responses with Cache-Control: no-store and service_unavailable error codes.
- Assert failed database sessions are rolled back and closed.
- Retain the separate missing-database-configuration test to ensure fail-closed behaviour does not silently fall back to per-process in-memory limits.

## Validation

- The focused Phase 52 security suite and required production quality gate must pass.
- Dependency/security scans and CodeQL must pass on the PR and post-merge master.
- All test data remains synthetic and isolated in the existing SQLite test harness.

## Guardrails

- No Production requests, login attempts, tenant records, documents, or messages are created.
- Production MEMORY_ENABLED=false is untouched.
- No secrets, connection strings, database configuration, hosting settings, or paid services are changed.
- Strict ₹0 recurring-cost constraint remains in force.
