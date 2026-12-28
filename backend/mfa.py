"""Standards-compliant TOTP MFA, encrypted secret storage, and one-time recovery codes (Phase 52)."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import re
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
import jwt
from jwt import InvalidTokenError

from backend.security import AuthenticationError


_TOTP_PREFIX = "aesgcm:mfa:v1:"
_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TOTP_STEP_SECONDS = 30
_TOTP_DIGITS = 6


def _derive_mfa_aes_key(key_material: str) -> bytes:
    cleaned = str(key_material or "").strip()
    if len(cleaned) < 32:
        raise ValueError("MFA encryption key material must be at least 32 characters.")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"warpdrive-admin-mfa-v1",
        info=b"totp-secret-aes-256-gcm",
    )
    return hkdf.derive(cleaned.encode("utf-8"))


def _mfa_aad(user_id: uuid.UUID | str) -> bytes:
    canonical = str(uuid.UUID(str(user_id).strip()))
    return f"admin-mfa:{canonical}".encode("utf-8")


def resolve_mfa_encryption_material(
    *,
    tenant_secret_encryption_key: str | None,
    jwt_secret: str | None,
) -> str:
    """Resolve explicit server-side key material for encrypting Admin TOTP secrets at rest."""
    for candidate in (tenant_secret_encryption_key, jwt_secret):
        cleaned = str(candidate or "").strip()
        if len(cleaned) >= 32:
            return cleaned
    raise ValueError("Server-side encryption key material is not configured for Admin MFA.")


def encrypt_mfa_secret(secret: str, *, key_material: str, user_id: uuid.UUID | str) -> str:
    cleaned = normalize_base32_secret(secret)
    key = _derive_mfa_aes_key(key_material)
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, cleaned.encode("ascii"), _mfa_aad(user_id))
    return f"{_TOTP_PREFIX}{base64.urlsafe_b64encode(nonce + ciphertext).decode('ascii')}"


def decrypt_mfa_secret(token: str, *, key_material: str, user_id: uuid.UUID | str) -> str:
    if not isinstance(token, str) or not token.startswith(_TOTP_PREFIX):
        raise ValueError("Encrypted MFA secret format is invalid.")
    key = _derive_mfa_aes_key(key_material)
    raw = base64.urlsafe_b64decode(token[len(_TOTP_PREFIX) :].encode("ascii"))
    if len(raw) < 13:
        raise ValueError("Encrypted MFA secret payload is truncated.")
    nonce, ciphertext = raw[:12], raw[12:]
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _mfa_aad(user_id))
    except InvalidTag as exc:
        raise ValueError("Encrypted MFA secret authentication failed.") from exc
    return normalize_base32_secret(plaintext.decode("ascii"))


def generate_totp_secret(num_bytes: int = 20) -> str:
    """Generate a CSPRNG RFC 4648 Base32 secret (160-bit default)."""
    raw = os.urandom(num_bytes)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def normalize_base32_secret(secret: str) -> str:
    compact = re.sub(r"[^A-Za-z2-7]", "", str(secret or "")).upper()
    if len(compact) < 16:
        raise ValueError("Invalid TOTP secret.")
    return compact


def _decode_base32(secret: str) -> bytes:
    norm = normalize_base32_secret(secret)
    pad = (-len(norm)) % 8
    return base64.b32decode(norm + ("=" * pad), casefold=True)


def compute_totp_code(secret: str, *, for_time: float | None = None, step_offset: int = 0) -> tuple[str, int]:
    """Compute a standard 6-digit RFC 6238 TOTP code and its integer time-step."""
    ts = int(time.time() if for_time is None else for_time)
    step = (ts // _TOTP_STEP_SECONDS) + step_offset
    key = _decode_base32(secret)
    msg = struct.pack(">Q", step)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{code_int % (10 ** _TOTP_DIGITS):0{_TOTP_DIGITS}d}", step


def verify_totp_code(
    secret: str,
    code: str,
    *,
    for_time: float | None = None,
    valid_window: int = 1,
    last_used_step: int | None = None,
) -> tuple[bool, int | None]:
    """Verify a 6-digit TOTP code within ±valid_window steps while blocking single-step replay."""
    cleaned = re.sub(r"[\s-]", "", str(code or ""))
    if not cleaned.isdigit() or len(cleaned) != _TOTP_DIGITS:
        return False, None

    matched_step: int | None = None
    for delta in range(-valid_window, valid_window + 1):
        expected, step = compute_totp_code(secret, for_time=for_time, step_offset=delta)
        if hmac.compare_digest(expected, cleaned):
            matched_step = step
            break

    if matched_step is None:
        return False, None
    if last_used_step is not None and matched_step <= int(last_used_step):
        return False, None
    return True, matched_step


def build_otpauth_uri(secret: str, *, account_email: str, issuer: str = "WarpDrive Assistant") -> str:
    label = f"{quote(issuer)}:{quote(account_email)}"
    return (
        f"otpauth://totp/{label}?secret={normalize_base32_secret(secret)}"
        f"&issuer={quote(issuer)}&algorithm=SHA1&digits={_TOTP_DIGITS}&period={_TOTP_STEP_SECONDS}"
    )


def generate_recovery_codes(count: int = 8) -> list[str]:
    """Generate CSPRNG one-time recovery codes formatted as `XXXX-XXXX`."""
    codes: list[str] = []
    for _ in range(count):
        left = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(4))
        right = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(4))
        codes.append(f"{left}-{right}")
    return codes


def normalize_recovery_code(raw_code: str) -> str:
    compact = re.sub(r"[^A-Za-z0-9]", "", str(raw_code or "")).upper()
    if len(compact) != 8:
        raise ValueError("Invalid recovery code format.")
    return compact


def hash_recovery_code(user_id: uuid.UUID | str, raw_code: str) -> str:
    canonical_uid = str(uuid.UUID(str(user_id).strip()))
    norm_code = normalize_recovery_code(raw_code)
    return hashlib.sha256(f"{canonical_uid}|{norm_code}".encode("utf-8")).hexdigest()


def create_mfa_challenge_token(
    *,
    user_id: uuid.UUID,
    token_version: int,
    jwt_secret: str,
    expires_seconds: int = 300,
) -> str:
    """Create a short-lived signed JWT strictly scoped to Admin MFA verification."""
    if not isinstance(jwt_secret, str) or len(jwt_secret) < 32:
        raise ValueError("JWT signing secret must be at least 32 characters.")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "ver": int(token_version),
        "type": "mfa_challenge",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_seconds)).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, jwt_secret, algorithm="HS256")


def decode_mfa_challenge_token(token: str, *, jwt_secret: str) -> dict[str, Any]:
    """Decode and strictly verify an Admin MFA challenge token."""
    if not isinstance(token, str) or not token.strip():
        raise AuthenticationError("Missing MFA challenge token.")
    try:
        payload = jwt.decode(
            token,
            jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "ver", "type", "exp", "iat", "jti"]},
        )
    except InvalidTokenError as exc:
        raise AuthenticationError("Invalid or expired MFA challenge.") from exc

    if payload.get("type") != "mfa_challenge":
        raise AuthenticationError("Invalid MFA challenge token type.")
    if not isinstance(payload.get("ver"), int) or isinstance(payload.get("ver"), bool):
        raise AuthenticationError("Invalid MFA challenge token version.")
    try:
        uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise AuthenticationError("Invalid MFA challenge subject.") from exc
    return payload
