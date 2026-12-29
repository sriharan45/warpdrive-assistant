"""Server-side encryption at rest and redaction helpers for per-tenant DB credentials (Phase 34)."""

from __future__ import annotations

import base64
import os
import re
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


_TOKEN_PREFIX = "aesgcm:v1:"
_URI_SECRET_RE = re.compile(r"(?:postgres(?:ql)?(?:\+[a-z0-9_]+)?://|Bearer\s+)[^\s\"'<>]+", re.IGNORECASE)


class TenantEncryptionConfigError(RuntimeError):
    """Raised when server-side tenant encryption key material is missing or invalid."""


class TenantEncryptionDecryptError(RuntimeError):
    """Raised when encrypted tenant connection URI cannot be authenticated/decrypted."""


def redact_connection_uris(raw_text: str | None) -> str:
    """Strip any database URI credentials or bearer tokens before logging or persisting error summaries."""
    text = str(raw_text or "").strip()
    if not text:
        return ""
    redacted = _URI_SECRET_RE.sub("[REDACTED_CREDENTIAL]", text)
    return redacted[:500]


def _derive_aes_key(encryption_key: str | None) -> bytes:
    cleaned = str(encryption_key or "").strip()
    if len(cleaned) < 32:
        raise TenantEncryptionConfigError(
            "TENANT_SECRET_ENCRYPTION_KEY (minimum 32 characters) must be configured."
        )
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"warpdrive-tenant-uri-v1",
        info=b"aes-256-gcm",
    )
    return hkdf.derive(cleaned.encode("utf-8"))


def _aad_for_employee(employee_id: str | uuid.UUID) -> bytes:
    canonical = str(uuid.UUID(str(employee_id).strip()))
    return f"tenant:{canonical}".encode("utf-8")


def encrypt_tenant_uri(
    raw_uri: str,
    *,
    encryption_key: str | None,
    employee_id: str | uuid.UUID,
) -> str:
    """Encrypt a tenant database URI using AES-256-GCM bound to the owning employee UUID."""
    uri = str(raw_uri or "").strip()
    if not uri:
        raise ValueError("Tenant database URI cannot be empty.")
    key = _derive_aes_key(encryption_key)
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, uri.encode("utf-8"), _aad_for_employee(employee_id))
    encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{_TOKEN_PREFIX}{encoded}"


def decrypt_tenant_uri(
    encrypted_token: str,
    *,
    encryption_key: str | None,
    employee_id: str | uuid.UUID,
) -> str:
    """Decrypt and authenticate an employee's encrypted tenant database URI."""
    token = str(encrypted_token or "").strip()
    if not token.startswith(_TOKEN_PREFIX):
        raise TenantEncryptionDecryptError("Encrypted tenant URI token format is invalid.")
    key = _derive_aes_key(encryption_key)
    raw_b64 = token[len(_TOKEN_PREFIX) :]
    try:
        payload = base64.urlsafe_b64decode(raw_b64.encode("ascii"))
    except Exception as exc:
        raise TenantEncryptionDecryptError("Encrypted tenant URI payload could not be decoded.") from exc
    if len(payload) < 13:
        raise TenantEncryptionDecryptError("Encrypted tenant URI payload is truncated.")
    nonce, ciphertext = payload[:12], payload[12:]
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _aad_for_employee(employee_id))
    except InvalidTag as exc:
        raise TenantEncryptionDecryptError("Tenant URI authentication failed for employee identity.") from exc
    decoded = plaintext.decode("utf-8").strip()
    if not decoded:
        raise TenantEncryptionDecryptError("Decrypted tenant URI is empty.")
    return decoded


_INVITATION_TOKEN_PREFIX_V1 = "aesgcm:invitation:v1:"
_INVITATION_TOKEN_PREFIX = "aesgcm:invitation:v2:"


def _derive_invitation_aes_key(key_material: str | None) -> bytes:
    """Derive an invitation-only AES key, cryptographically separated from tenant URI keys."""
    cleaned = str(key_material or "").strip()
    if len(cleaned) < 32:
        raise TenantEncryptionConfigError(
            "TENANT_SECRET_ENCRYPTION_KEY (minimum 32 characters) must be configured."
        )
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"warpdrive-invitation-token-v2",
        info=b"aes-256-gcm-invitation-outbox",
    )
    return hkdf.derive(cleaned.encode("utf-8"))


def encrypt_invitation_token(raw_token: str, *, key_material: str | None, invitation_id: str | uuid.UUID) -> str:
    """Encrypt a raw invitation token with an invitation-purpose AES key and scoped AAD."""
    token = str(raw_token or "").strip()
    if not token:
        raise ValueError("Invitation token cannot be empty.")
    key = _derive_invitation_aes_key(key_material)
    nonce = os.urandom(12)
    aad = f"invitation:{uuid.UUID(str(invitation_id))}".encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, token.encode("utf-8"), aad)
    encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{_INVITATION_TOKEN_PREFIX}{encoded}"


def decrypt_invitation_token(encrypted_token: str, *, key_material: str | None, invitation_id: str | uuid.UUID) -> str:
    """Authenticate and decrypt v2 invitation tokens and legacy v1 outbox tokens."""
    token = str(encrypted_token or "").strip()
    if token.startswith(_INVITATION_TOKEN_PREFIX):
        prefix = _INVITATION_TOKEN_PREFIX
        key = _derive_invitation_aes_key(key_material)
    elif token.startswith(_INVITATION_TOKEN_PREFIX_V1):
        # Backward compatibility for pending jobs written before Phase 92.
        prefix = _INVITATION_TOKEN_PREFIX_V1
        key = _derive_aes_key(key_material)
    else:
        raise TenantEncryptionDecryptError("Encrypted invitation token format is invalid.")
    try:
        payload = base64.urlsafe_b64decode(token[len(prefix):].encode("ascii"))
        if len(payload) < 13:
            raise ValueError("truncated")
        aad = f"invitation:{uuid.UUID(str(invitation_id))}".encode("utf-8")
        plaintext = AESGCM(key).decrypt(payload[:12], payload[12:], aad)
        decoded = plaintext.decode("utf-8").strip()
        if not decoded:
            raise ValueError("empty")
        return decoded
    except Exception as exc:
        raise TenantEncryptionDecryptError("Encrypted invitation token could not be authenticated.") from exc
