"""TinyLM FastAPI backend package (Phase 18).

Keep package imports lightweight: importing backend.config must not eagerly import
the complete FastAPI application and all of its optional route dependencies.
"""

from __future__ import annotations

from typing import Any

from backend.config import BackendSettings, DefaultGenerationSettings, load_backend_settings


def create_app(*args: Any, **kwargs: Any) -> Any:
    """Lazily import and delegate to the FastAPI application factory."""
    from backend.app import create_app as _create_app

    return _create_app(*args, **kwargs)


__all__ = [
    "BackendSettings",
    "DefaultGenerationSettings",
    "create_app",
    "load_backend_settings",
]
