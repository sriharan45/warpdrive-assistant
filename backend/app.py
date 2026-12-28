"""FastAPI application factory, security middleware, and exception handlers (Phase 18)."""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
import time
from typing import Any
import uuid

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.admin_analytics_routes import admin_analytics_router
from backend.admin_chat_routes import admin_chat_router
from backend.admin_employee_routes import admin_employee_router
from backend.auth_routes import auth_router
from backend.chat_routes import chat_router
from backend.config import BackendSettings, load_backend_settings
from backend.document_routes import document_router
from backend.lifespan import create_lifespan
from backend.memory_routes import memory_router
from backend.rate_limit import RateLimitUnavailableError
from backend.routes import router
from backend.schemas import ErrorResponse


logger = logging.getLogger("tinylm.backend")


def _safe_route_path(scope: Scope) -> str:
    """Return the registered route template, never raw URL path segments."""
    route = scope.get("route")
    route_path = getattr(route, "path", None)
    return route_path if isinstance(route_path, str) else "<unmatched>"


class RequestContextMiddleware:
    """Attach a server-generated request ID and emit sanitized error/slow-request logs."""

    def __init__(self, app: ASGIApp, slow_request_ms: int = 3_000) -> None:
        self.app = app
        self.slow_request_ms = slow_request_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started_at = time.perf_counter()
        response_status = status.HTTP_500_INTERNAL_SERVER_ERROR
        response_started = False
        failure_logged = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_status, response_started
            if message.get("type") == "http.response.start":
                response_status = int(message.get("status", 500))
                response_started = True
                request_path = str(scope.get("path") or "")
                is_api_response = request_path == "/api" or request_path.startswith("/api/")
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != b"x-request-id"
                    and not (is_api_response and name.lower() == b"cache-control")
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                if is_api_response:
                    # Authenticated and other API responses may contain private employee or company data.
                    # Prevent browsers and intermediary HTTP caches from storing any API response.
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception as exc:
            failure_logged = True
            response_status = status.HTTP_500_INTERNAL_SERVER_ERROR
            logger.error(
                json.dumps(
                    {
                        "event": "request_exception",
                        "request_id": request_id,
                        "method": str(scope.get("method", "")),
                        "path": _safe_route_path(scope),
                        "exception_type": type(exc).__name__,
                    },
                    separators=(",", ":"),
                )
            )
            if not response_started:
                response = JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content=ErrorResponse(
                        detail="Internal server error.",
                        error_code="internal_error",
                    ).model_dump(),
                )
                await response(scope, receive, send_with_request_id)
        finally:
            duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
            if not failure_logged and (
                response_status >= 500
                or response_status == status.HTTP_429_TOO_MANY_REQUESTS
                or duration_ms >= self.slow_request_ms
            ):
                log_payload = {
                    "event": "http_request",
                    "request_id": request_id,
                    "method": str(scope.get("method", "")),
                    "path": _safe_route_path(scope),
                    "status_code": response_status,
                    "duration_ms": duration_ms,
                }
                log_method = logger.error if response_status >= 500 else logger.warning
                log_method(json.dumps(log_payload, separators=(",", ":")))


async def _send_json_error(send: Send, status_code: int, detail: str, error_code: str) -> None:
    payload = ErrorResponse(detail=detail, error_code=error_code).model_dump()
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


HSTS_HEADER_VALUE = b"max-age=31536000; includeSubDomains"


def _is_https_request(scope: Scope) -> bool:
    """Detect HTTPS either directly or behind Render's TLS-terminating reverse proxy."""
    if str(scope.get("scheme") or "").lower() == "https":
        return True
    for header_name, header_val in scope.get("headers") or ():
        if header_name.lower() == b"x-forwarded-proto":
            first_proto = header_val.decode("latin-1").split(",", 1)[0].strip().lower()
            if first_proto == "https":
                return True
    return False


class SecurityHeadersMiddleware:
    """Apply browser security headers to HTTP responses and HSTS only on HTTPS."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        is_https = _is_https_request(scope)

        async def send_with_security_headers(message: Message) -> None:
            if message.get("type") == "http.response.start":
                protected_headers = {
                    b"strict-transport-security",
                    b"x-content-type-options",
                    b"cross-origin-resource-policy",
                }
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() not in protected_headers
                ]
                headers.extend(
                    [
                        (b"x-content-type-options", b"nosniff"),
                        (b"cross-origin-resource-policy", b"same-origin"),
                    ]
                )
                if is_https:
                    headers.append((b"strict-transport-security", HSTS_HEADER_VALUE))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


class ApiNoStoreCacheMiddleware:
    """Ensure every HTTP response under `/api` (including CORS preflights) enforces Cache-Control: no-store."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_path = str(scope.get("path") or "")
        if request_path != "/api" and not request_path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        async def send_with_no_store(message: Message) -> None:
            if message.get("type") == "http.response.start":
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != b"cache-control"
                ]
                headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_no_store)


class RequestSizeLimitMiddleware:
    """ASGI middleware bounding both declared Content-Length and chunked/streamed bodies."""

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        upload_max_bytes: int | None = None,
        upload_paths: tuple[str, ...] = ("/api/admin/documents/upload",),
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.upload_max_bytes = upload_max_bytes if upload_max_bytes is not None else max_bytes
        self.upload_paths = frozenset(upload_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or ""
        effective_max = self.upload_max_bytes if path in self.upload_paths else self.max_bytes

        for header_name, header_val in scope.get("headers") or ():
            if header_name.lower() == b"content-length":
                try:
                    declared_len = int(header_val.decode("ascii"))
                except (UnicodeDecodeError, ValueError):
                    await _send_json_error(
                        send,
                        status.HTTP_400_BAD_REQUEST,
                        "Invalid Content-Length header.",
                        "invalid_content_length",
                    )
                    return
                if declared_len < 0:
                    await _send_json_error(
                        send,
                        status.HTTP_400_BAD_REQUEST,
                        "Invalid Content-Length header.",
                        "invalid_content_length",
                    )
                    return
                if declared_len > effective_max:
                    await _send_json_error(
                        send,
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        f"Request body exceeds maximum allowed size of {effective_max} bytes.",
                        "payload_too_large",
                    )
                    return

        chunks: list[bytes] = []
        total_bytes = 0
        more_body = True

        while more_body:
            message = await receive()
            msg_type = message.get("type")
            if msg_type == "http.disconnect":
                return
            if msg_type == "http.request":
                chunk = message.get("body", b"")
                total_bytes += len(chunk)
                if total_bytes > effective_max:
                    await _send_json_error(
                        send,
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        f"Request body exceeds maximum allowed size of {effective_max} bytes.",
                        "payload_too_large",
                    )
                    return
                chunks.append(chunk)
                more_body = bool(message.get("more_body", False))
            else:
                break

        body_index = 0
        empty_body_pending = not chunks

        async def replay_receive() -> Message:
            nonlocal body_index, empty_body_pending
            if body_index < len(chunks):
                # Hand the original ASGI bytes to the downstream parser, then drop
                # our reference so UploadFile's spooled stream becomes the owner.
                chunk = chunks[body_index]
                chunks[body_index] = b""
                body_index += 1
                return {
                    "type": "http.request",
                    "body": chunk,
                    "more_body": body_index < len(chunks),
                }
            if empty_body_pending:
                empty_body_pending = False
                return {"type": "http.request", "body": b"", "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)


def _status_to_error_code(status_code: int) -> str:
    mapping = {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        409: "conflict",
        413: "payload_too_large",
        422: "validation_error",
        429: "rate_limited",
        500: "internal_error",
        503: "service_unavailable",
        504: "gateway_timeout",
    }
    return mapping.get(status_code, f"http_{status_code}")


def create_app(
    settings: BackendSettings | None = None,
    engine_factory: Callable[[BackendSettings], Any] | None = None,
) -> FastAPI:
    """Create and configure the TinyLM FastAPI application."""
    resolved_settings = settings or load_backend_settings()
    resolved_settings.validate()

    app = FastAPI(
        title="TinyLM Inference API",
        version="0.1.0",
        lifespan=create_lifespan(settings=resolved_settings, engine_factory=engine_factory),
    )

    # CORS stays outermost. RequestContextMiddleware catches unhandled API exceptions
    # inside CORS so allowed browser origins receive CORS headers on sanitized 500 responses.
    app.add_middleware(
        RequestSizeLimitMiddleware,
        max_bytes=resolved_settings.max_request_bytes,
        upload_max_bytes=resolved_settings.max_upload_file_bytes + 65_536,
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
    )
    app.add_middleware(ApiNoStoreCacheMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        summary_parts: list[str] = []
        for err in errors[:5]:
            loc = ".".join(str(part) for part in err.get("loc", ()))
            msg = str(err.get("msg", "Invalid value"))
            summary_parts.append(f"{loc}: {msg}" if loc else msg)
        detail = "; ".join(summary_parts) if summary_parts else "Invalid request payload."
        payload = ErrorResponse(detail=detail, error_code="validation_error").model_dump()
        return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content=payload)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        payload = ErrorResponse(
            detail=str(exc.detail),
            error_code=_status_to_error_code(exc.status_code),
        ).model_dump()
        return JSONResponse(status_code=exc.status_code, content=payload, headers=exc.headers)

    @app.exception_handler(RateLimitUnavailableError)
    async def rate_limit_unavailable_handler(_request: Request, exc: RateLimitUnavailableError) -> JSONResponse:
        logger.warning("Rate limiter unavailable: %s", type(exc).__name__)
        payload = ErrorResponse(
            detail="Security rate-limiting service is temporarily unavailable. Please retry shortly.",
            error_code="service_unavailable",
        ).model_dump()
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error in TinyLM API: %s", type(exc).__name__)
        payload = ErrorResponse(
            detail="Internal server error.",
            error_code="internal_error",
        ).model_dump()
        return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content=payload)

    app.include_router(router)
    app.include_router(auth_router)
    app.include_router(document_router)
    app.include_router(chat_router)
    app.include_router(memory_router)
    app.include_router(admin_chat_router)
    app.include_router(admin_employee_router)
    app.include_router(admin_analytics_router)
    return app
