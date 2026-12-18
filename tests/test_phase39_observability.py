"""Phase 39 tests for request correlation, safe diagnostics, and health probes."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import BackendSettings


ALLOWED_ORIGIN = "https://portal.example"


def _build_test_app():
    settings = BackendSettings(
        database_url="sqlite:///:memory:",
        jwt_secret="phase39-test-jwt-secret-key-at-least-32-bytes",
        llm_provider="gemini",
        gemini_api_key="test-key-not-used-by-these-tests",
        allowed_origins=(ALLOWED_ORIGIN,),
        cookie_secure=True,
    )
    app = create_app(settings=settings)

    def fail_without_leaking_details() -> dict[str, str]:
        raise RuntimeError("private exception detail must never reach the response")

    app.add_api_route(
        "/_phase39_test/unhandled-error",
        fail_without_leaking_details,
        methods=["GET"],
        include_in_schema=False,
    )
    return app


def test_liveness_probe_is_database_free_and_has_request_id() -> None:
    app = _build_test_app()

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(
            "/health/live",
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-request-id"])
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_unhandled_error_is_sanitized_correlated_and_cors_enabled() -> None:
    app = _build_test_app()

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(
            "/_phase39_test/unhandled-error",
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert response.status_code == 500
    assert response.json() == {
        "detail": "Internal server error.",
        "error_code": "internal_error",
    }
    assert "private exception detail" not in response.text
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-request-id"])
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
