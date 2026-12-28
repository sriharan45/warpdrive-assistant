# Phase 63 — PyMuPDF 2.3 Import and Extraction Compatibility

**Status:** Migration prepared on an isolated branch; CI and Preview runtime validation pending.

## Changes

- Raise pymupdf in both runtime dependency files from >=1.24.0,<2.0.0 to >=2.3,<3.0.0.
- Replace legacy import fitz with import pymupdf in the backend PDF extractor and page-count helper.
- Update the three PDF fixture test modules to import and call pymupdf.
- Retarget the PyMuPDF-failure fallback mock from fitz.open to pymupdf.open, ensuring the pypdf fallback test intercepts the actual module imported by the backend.
- Preserve the UTF-8 BOM in requirements-render.txt.

## Compatibility review

- PyMuPDF 2.3 was released on December 18, 2026. Python 3.11+ is required; the project runs Python 3.12. https://pypi.org/project/pymupdf/2.3/
- Upstream deprecates the fitz module alias and recommends import pymupdf; the backend and PDF test fixtures now use the supported module name. https://pymupdf.readthedocs.io/en/latest/faq/index.html
- The document path continues to use Document, Page.get_text('text'), needs_pass, is_encrypted, and document close semantics. The 2.0 tutorial documents text as plain text with line breaks. No new extraction format or output schema is introduced. https://pymupdf.readthedocs.io/en/2.0/tutorial.html
- PyMuPDF 2.x includes Layout and PyMuPDF4LLM features. This app does not call Document.to_markdown(), to_json(), chart extraction, or the optional chart add-on; existing text extraction remains the application path. https://pymupdf.io/changelog
- The optional chart-to-table functionality in 2.3 requires a separate package and CUDA/MPS support; it is not enabled or installed by this change. https://pymupdf.io/changelog

## Validation

The protected pull request runs the full Phase 42 product-quality suite, including PDF extraction/fallback, API, auth, tenant isolation, frontend tests and build; employee-memory regression suites; Python and frontend dependency/security scans; and Python plus JavaScript/TypeScript CodeQL.

After merge, verify the Render Production deployment and health endpoints. If the new PDF package causes an unacceptable memory/startup regression on the Free service, revert the package upgrade while retaining the pymupdf import migration on the compatible 1.x line.

## Scope and safety

Only the two dependency constraints, backend PDF ingestion module, three PDF test modules, and this report change. No DB schema/data, Neon vectors, original document blobs, user accounts, secrets, environment variables, privacy flags, production settings, or paid services are changed.
