# Phase 64 — Bounded Request-Body Replay Memory

**Status:** Implementation prepared; pull-request CI validation pending.  
**Base:** Phase 63 merge `a1714da63697c6ec9e205eddccd7b8b87f2bc71b`.

## Problem

The request-size middleware already enforces both declared `Content-Length` and chunked-body limits before the request reaches the route. However, after collecting the bounded ASGI chunks, it concatenated them into one additional full-size `bytes` object with `b"".join(chunks)`. During large multipart uploads, that extra request-body copy coexisted with the chunk references and the upload parser's spooled file; the document route then reads the file into the single bytes value required by validation, storage, and extraction.

## Changes

- Kept the existing pre-route size checks, upload-specific 15 MB limit, general request-body limit, invalid Content-Length handling, and 413 response contract unchanged.
- Replayed the original ASGI request chunks directly instead of joining them into a second full-body `bytes` object.
- Cleared each chunk reference from the middleware list as soon as it is handed to the downstream parser, releasing consumed buffers progressively.
- Preserved empty-body behavior and the original multi-message ASGI `more_body` sequencing.
- Added direct ASGI regressions asserting the receiving application observes original chunk boundaries/final-message semantics and that both declared Content-Length and streamed oversized bodies still return 413 before the inner app runs.
- Added this targeted regression to the protected product-quality gate.
- Updated the Phase 63 report with its merge and validation/deployment status.

## Safety and scope

- No new temporary plaintext files or storage provider changes.
- No request-size limits, upload limits, route authentication, content validation, storage semantics, or response contracts changed.
- No schema, migration, database, tenant, secret, privacy, or paid-infrastructure changes.
- The change is limited to bounded in-memory chunk replay, its direct ASGI test, CI invocation, and phase reports.

## Validation

The PR product-quality gate, dependency/static security scans, CodeQL, and employee-memory regression workflow must pass before merge.
