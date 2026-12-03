"""Uvicorn CLI entry point for TinyLM FastAPI backend (Phase 18)."""

from __future__ import annotations

import uvicorn

from backend.app import create_app
from backend.config import load_backend_settings


def main() -> None:
    """Load validated settings and serve TinyLM FastAPI app via Uvicorn."""
    settings = load_backend_settings()
    app = create_app(settings=settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
