"""Cryptographic password hashing, JWT tokens, rate limiting, and audit sanitization (Phase 21)."""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import re
import secrets
import threading
import time
from typing import Any
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import jwt
from jwt import InvalidTokenError


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_SENSITIVE_METADATA_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "current_password",
        "new_password",
        "activation_code",
        "activation_code_hash",
        "token",
        "raw_token",
        "token_hash",
        "access_token",
        "refresh_token",
        "invitation_token",
        "invitation_url",
        "jwt",
        "jwt_secret",
        "secret",
        "api_key",
        "authorization",
        "cookie",
        "database_url",
    }
)

_SENSITIVE_METADATA_KEYS_NORMALIZED = frozenset(
    re.sub(r"[^a-z0-9]", "", item) for item in _SENSITIVE_METADATA_KEYS
)

# Balanced Argon2id parameters suitable for CPU-only 512 MB cloud containers and OWASP guidance.
_ARGON2_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=19_456,  # 19 MiB
    parallelism=1,
    hash_len=32,
    salt_len=16,
)


class AuthenticationError(Exception):
    """Raised when credentials or tokens fail verification."""


def ensure_utc(dt: datetime) -> datetime:
    """Normalize SQLite naive datetimes and PostgreSQL aware datetimes to UTC-aware."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_email(email: str) -> str:
    """Trim, lowercase, and validate basic email syntax."""
    if not isinstance(email, str):
        raise ValueError("Email must be a string.")
    cleaned = email.strip().lower()
    if not cleaned or len(cleaned) > 320 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid email address format.")
    return cleaned


def validate_password_strength(password: str) -> str:
    """Enforce baseline password length and character diversity without storing plaintext."""
    if not isinstance(password, str):
        raise ValueError("Password must be a string.")
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters long.")
    if len(password) > 128:
        raise ValueError("Password must not exceed 128 characters.")
    has_letter = any(ch.isalpha() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    if not (has_letter and has_digit):
        raise ValueError("Password must contain at least one letter and one digit.")
    return password


def hash_password(password: str, enforce_policy: bool = True) -> str:
    """Hash a password using Argon2id."""
    if enforce_policy:
        validate_password_strength(password)
    elif not isinstance(password, str) or not password:
        raise ValueError("Password must not be empty.")
    return _ARGON2_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify plaintext password against stored Argon2id hash in constant time."""
    if not isinstance(password, str) or not password or not isinstance(password_hash, str) or not password_hash:
        return False
    try:
        return bool(_ARGON2_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def generate_secure_token(num_bytes: int = 32) -> tuple[str, str]:
    """Generate a cryptographically random URL-safe token and its SHA-256 hex digest."""
    raw_token = secrets.token_urlsafe(num_bytes)
    return raw_token, hash_token(raw_token)


def hash_token(raw_token: str) -> str:
    """Compute lowercase SHA-256 hex digest of an opaque token."""
    if not isinstance(raw_token, str) or not raw_token:
        raise ValueError("Token must be a non-empty string.")
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    """Constant-time string comparison helper."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


_ACTIVATION_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_activation_code() -> str:
    """Generate a high-entropy human-typeable one-time activation code (`WD-XXXX-XXXX`)."""
    part1 = "".join(secrets.choice(_ACTIVATION_CODE_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(_ACTIVATION_CODE_ALPHABET) for _ in range(4))
    return f"WD-{part1}-{part2}"


def normalize_activation_code(raw_code: str) -> str:
    """Canonicalize activation code input ignoring whitespace, dashes, and case."""
    if not isinstance(raw_code, str):
        raise ValueError("Activation code must be a string.")
    compact = re.sub(r"[^A-Za-z0-9]", "", raw_code).upper()
    if len(compact) < 6 or len(compact) > 64:
        raise ValueError("Invalid activation code format.")
    return compact


def hash_activation_code(email: str, raw_code: str) -> str:
    """Bind normalized email and activation code with SHA-256 before persistence."""
    norm_email = normalize_email(email)
    norm_code = normalize_activation_code(raw_code)
    return hashlib.sha256(f"{norm_email}|{norm_code}".encode("utf-8")).hexdigest()


def create_access_token(
    user_id: uuid.UUID,
    role: str,
    token_version: int,
    jwt_secret: str,
    expires_minutes: int = 15,
) -> tuple[str, int]:
    """Create a short-lived signed HS256 JWT access token and return (token, expires_in_sec)."""
    if not isinstance(jwt_secret, str) or len(jwt_secret) < 32:
        raise ValueError("JWT signing secret must be at least 32 characters.")
    if role not in {"admin", "employee"}:
        raise ValueError(f"Unsupported role for JWT: {role!r}.")

    now = datetime.now(timezone.utc)
    ttl_seconds = int(expires_minutes) * 60
    exp = now + timedelta(seconds=ttl_seconds)
    payload = {
        "sub": str(user_id),
        "role": role,
        "ver": int(token_version),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": str(uuid.uuid4()),
    }
    encoded = jwt.encode(payload, jwt_secret, algorithm="HS256")
    return encoded, ttl_seconds


def decode_access_token(token: str, jwt_secret: str) -> dict[str, Any]:
    """Verify JWT signature, expiry, and claims structure."""
    if not isinstance(token, str) or not token.strip():
        raise AuthenticationError("Missing access token.")
    if not isinstance(jwt_secret, str) or len(jwt_secret) < 32:
        raise AuthenticationError("Server JWT configuration is invalid.")

    try:
        payload = jwt.decode(
            token,
            jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "role", "ver", "type", "exp", "iat"]},
        )
    except InvalidTokenError as exc:
        raise AuthenticationError("Invalid or expired access token.") from exc

    if payload.get("type") != "access":
        raise AuthenticationError("Invalid token type.")
    if payload.get("role") not in {"admin", "employee"}:
        raise AuthenticationError("Invalid token role claim.")
    if not isinstance(payload.get("ver"), int) or isinstance(payload.get("ver"), bool):
        raise AuthenticationError("Invalid token version claim.")
    try:
        uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise AuthenticationError("Invalid subject identifier.") from exc

    return payload


def _sanitize_audit_metadata_value(value: Any) -> Any:
    """Recursively sanitize dictionaries at any depth inside audit metadata containers."""
    if isinstance(value, dict):
        return sanitize_audit_metadata(value)
    if isinstance(value, list):
        return [_sanitize_audit_metadata_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def sanitize_audit_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Recursively strip or redact secret/token/password keys before persisting audit logs."""
    if not metadata:
        return {}
    if not isinstance(metadata, dict):
        raise ValueError("Audit metadata must be a dictionary.")

    cleaned: dict[str, Any] = {}
    for key, val in metadata.items():
        key_str = str(key)
        lowered = key_str.lower()
        normalized_key = re.sub(r"[^a-z0-9]", "", lowered)
        if normalized_key in _SENSITIVE_METADATA_KEYS_NORMALIZED or any(
            frag in normalized_key for frag in ("password", "secret", "token", "apikey", "authorization")
        ):
            cleaned[key_str] = "[REDACTED]"
        elif isinstance(val, dict):
            cleaned[key_str] = sanitize_audit_metadata(val)
        elif isinstance(val, list):
            cleaned[key_str] = _sanitize_audit_metadata_value(val)
        elif isinstance(val, (str, int, float, bool)) or val is None:
            cleaned[key_str] = val
        else:
            cleaned[key_str] = str(val)
    return cleaned


class LoginRateLimiter:
    """Thread-safe sliding-window failed-login rate limiter keyed by IP and normalized email."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 300) -> None:
        if max_attempts < 1 or window_seconds < 1:
            raise ValueError("Rate limiter parameters must be positive integers.")
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def is_blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._failures.get(key)
            if not bucket:
                return False
            self._prune(bucket, now)
            if not bucket:
                self._failures.pop(key, None)
                return False
            return len(bucket) >= self.max_attempts

    def record_failure(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            bucket = self._failures[key]
            self._prune(bucket, now)
            bucket.append(now)
            return len(bucket)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window request rate limiter keyed by user/endpoint key."""

    def __init__(self, max_requests: int = 20, window_seconds: int = 60) -> None:
        if max_requests < 1 or window_seconds < 1:
            raise ValueError("Rate limiter parameters must be positive integers.")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._requests: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def allow_request(self, key: str) -> tuple[bool, int]:
        """Record a request if under limit; return `(allowed, retry_after_seconds)`."""
        now = time.monotonic()
        with self._lock:
            bucket = self._requests[key]
            self._prune(bucket, now)
            if len(bucket) >= self.max_requests:
                oldest = bucket[0]
                retry_after = max(1, int((oldest + self.window_seconds) - now) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0


def extract_client_ip(
    remote_host: str | None,
    x_forwarded_for: str | None = None,
    trusted_proxy_cidrs: tuple[str, ...] = (),
) -> str:
    """Resolve client IP safely, trusting X-Forwarded-For ONLY when peer IP is a configured proxy."""
    peer = (remote_host or "").strip()
    if not peer:
        return "unknown"
    if not trusted_proxy_cidrs or not x_forwarded_for or not x_forwarded_for.strip():
        return peer

    try:
        peer_ip = ipaddress.ip_address(peer)
        trusted_nets = tuple(ipaddress.ip_network(cidr, strict=False) for cidr in trusted_proxy_cidrs)
    except ValueError:
        return peer

    if not any(peer_ip in net for net in trusted_nets):
        return peer

    # Walk right-to-left skipping trusted proxy hops so leftmost client spoofing is ignored.
    hops = [part.strip() for part in x_forwarded_for.split(",") if part.strip()]
    for hop in reversed(hops):
        try:
            hop_ip = ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not any(hop_ip in net for net in trusted_nets):
            return str(hop_ip)
    return peer
