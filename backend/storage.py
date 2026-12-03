"""Document upload validation and persistent storage abstraction (Phase 22)."""

from __future__ import annotations

import hashlib
import hmac
import io
import os
from pathlib import Path
import re
import threading
from typing import Any, Protocol
import uuid
import zipfile

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.models import DocumentBlob


MAX_UPLOAD_FILE_BYTES = 15 * 1024 * 1024  # 15 MB strict upload ceiling
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # Anti-zip-bomb ceiling for DOCX archives
ALLOWED_FILE_TYPES = frozenset({"pdf", "docx", "txt"})

_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,510}$")


class StorageError(RuntimeError):
    """Base error for document storage operations."""


class StorageConfigError(StorageError):
    """Raised when storage provider configuration is missing or invalid."""


class InvalidUploadError(ValueError):
    """Raised when an uploaded file fails extension, size, or content validation."""


class UploadTooLargeError(InvalidUploadError):
    """Raised when uploaded file size exceeds MAX_UPLOAD_FILE_BYTES."""


def sanitize_display_filename(filename: str | None) -> str:
    """Extract a safe display-only filename without directory components or control chars."""
    if not isinstance(filename, str):
        return "uploaded_document"
    tail = filename.replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in tail if ord(ch) >= 32 and ch != "\x7f").strip()
    return cleaned[:250] if cleaned else "uploaded_document"


def compute_sha256_hex(data: bytes) -> str:
    """Compute SHA-256 hex digest of raw uploaded document bytes."""
    return hashlib.sha256(data).hexdigest()


def validate_upload_file(
    filename: str | None,
    data: bytes,
    max_bytes: int = MAX_UPLOAD_FILE_BYTES,
) -> tuple[str, str, str]:
    """Validate upload extension, size limit, and actual binary/text signature.

    Returns `(file_type, safe_display_filename, sha256_checksum)`.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise InvalidUploadError("Uploaded payload must be raw bytes.")
    raw = bytes(data)
    if len(raw) == 0:
        raise InvalidUploadError("Uploaded file is empty (0 bytes).")
    if len(raw) > max_bytes:
        raise UploadTooLargeError(
            f"Uploaded file size ({len(raw)} bytes) exceeds maximum limit ({max_bytes} bytes)."
        )

    display_name = sanitize_display_filename(filename)
    ext = Path(display_name).suffix.lower().lstrip(".")
    if ext not in ALLOWED_FILE_TYPES:
        raise InvalidUploadError(
            f"Unsupported file type {ext!r}; allowed types are PDF, DOCX, and TXT."
        )

    if ext == "pdf":
        header_window = raw[:1024].lstrip()
        if not header_window.startswith(b"%PDF-"):
            raise InvalidUploadError("File content does not match PDF signature (%PDF-).")
    elif ext == "docx":
        if not raw.startswith(b"PK\x03\x04"):
            raise InvalidUploadError("File content does not match DOCX ZIP archive signature.")
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                names = set(zf.namelist())
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise InvalidUploadError("Invalid DOCX archive structure.")
                total_uncompressed = sum(info.file_size for info in zf.infolist())
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise InvalidUploadError("DOCX decompressed archive size exceeds safety limit.")
        except zipfile.BadZipFile as exc:
            raise InvalidUploadError("Corrupted DOCX archive.") from exc
    elif ext == "txt":
        if raw.startswith((b"%PDF-", b"PK\x03\x04", b"\x7fELF", b"MZ")):
            raise InvalidUploadError("Binary content cannot be uploaded as a TXT document.")
        if b"\x00" in raw:
            raise InvalidUploadError("TXT file contains invalid null bytes.")
        decoded_ok = False
        for encoding in ("utf-8", "utf-8-sig", "cp1252"):
            try:
                raw.decode(encoding)
                decoded_ok = True
                break
            except UnicodeDecodeError:
                continue
        if not decoded_ok:
            raise InvalidUploadError("TXT file is not valid readable text.")

    return ext, display_name, compute_sha256_hex(raw)


def build_safe_storage_key(document_id: uuid.UUID | str, checksum: str, file_type: str) -> str:
    """Build an immutable path-traversal-proof object key ignoring user filenames."""
    if file_type not in ALLOWED_FILE_TYPES:
        raise InvalidUploadError(f"Unsupported file_type: {file_type!r}")
    return f"documents/{document_id}/{checksum[:16]}.{file_type}"


def validate_storage_key(storage_key: str) -> str:
    """Validate storage key contains no traversal or OS path escapes."""
    if not isinstance(storage_key, str) or not storage_key.strip():
        raise StorageError("Storage key must be a non-empty string.")
    key = storage_key.strip()
    if "\\" in key or ":" in key or key.startswith("/") or ".." in key.split("/"):
        raise StorageError(f"Unsafe storage key rejected: {key!r}")
    if not _SAFE_KEY_RE.match(key):
        raise StorageError(f"Invalid storage key format: {key!r}")
    return key


class DocumentStorageProvider(Protocol):
    """Abstract storage interface supporting local development and Cloudflare R2."""

    provider_name: str

    def put_bytes(self, storage_key: str, data: bytes, content_type: str | None = None) -> str: ...
    def get_bytes(self, storage_key: str) -> bytes: ...
    def delete_object(self, storage_key: str) -> bool: ...
    def exists(self, storage_key: str) -> bool: ...


class LocalDocumentStorage:
    """Local filesystem development storage with strict root-containment traversal guards."""

    provider_name = "local"

    def __init__(self, base_dir: str | Path = "data/document_store") -> None:
        self.base_dir = Path(base_dir).resolve()

    def _resolve_safe_path(self, storage_key: str) -> Path:
        safe_key = validate_storage_key(storage_key)
        candidate = (self.base_dir / safe_key).resolve()
        if not candidate.is_relative_to(self.base_dir) or candidate == self.base_dir:
            raise StorageError("Path traversal outside document storage root blocked.")
        return candidate

    def put_bytes(self, storage_key: str, data: bytes, content_type: str | None = None) -> str:
        target = self._resolve_safe_path(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp_path.write_bytes(data)
            os.replace(tmp_path, target)
        except Exception as exc:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise StorageError(f"Failed writing document object: {type(exc).__name__}") from exc
        return storage_key

    def get_bytes(self, storage_key: str) -> bytes:
        target = self._resolve_safe_path(storage_key)
        if not target.is_file():
            raise FileNotFoundError(f"Stored object not found for key {storage_key!r}.")
        return target.read_bytes()

    def delete_object(self, storage_key: str) -> bool:
        target = self._resolve_safe_path(storage_key)
        if not target.is_file():
            return False
        target.unlink()
        return True

    def exists(self, storage_key: str) -> bool:
        return self._resolve_safe_path(storage_key).is_file()


class CloudflareR2Storage:
    """Cloudflare R2 S3-compatible object storage adapter for cloud deployment."""

    provider_name = "cloudflare_r2"

    def __init__(
        self,
        endpoint_url: str | None,
        bucket_name: str | None,
        access_key_id: str | None,
        secret_access_key: str | None,
        s3_client: Any | None = None,
    ) -> None:
        if s3_client is None:
            if not all([endpoint_url, bucket_name, access_key_id, secret_access_key]):
                raise StorageConfigError(
                    "Cloudflare R2 requires R2_ENDPOINT_URL, R2_BUCKET_NAME, "
                    "R2_ACCESS_KEY_ID, and R2_SECRET_ACCESS_KEY."
                )
            import boto3

            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                region_name="auto",
            )
        else:
            if not bucket_name:
                raise StorageConfigError("Cloudflare R2 bucket_name is required.")
            self._client = s3_client
        self.bucket_name = str(bucket_name)

    def put_bytes(self, storage_key: str, data: bytes, content_type: str | None = None) -> str:
        safe_key = validate_storage_key(storage_key)
        kwargs: dict[str, Any] = {
            "Bucket": self.bucket_name,
            "Key": safe_key,
            "Body": data,
        }
        if content_type:
            kwargs["ContentType"] = content_type
        try:
            self._client.put_object(**kwargs)
        except Exception as exc:
            raise StorageError(f"R2 upload failed: {type(exc).__name__}") from exc
        return safe_key

    def get_bytes(self, storage_key: str) -> bytes:
        safe_key = validate_storage_key(storage_key)
        try:
            resp = self._client.get_object(Bucket=self.bucket_name, Key=safe_key)
            return bytes(resp["Body"].read())
        except Exception as exc:
            raise StorageError(f"R2 download failed: {type(exc).__name__}") from exc

    def delete_object(self, storage_key: str) -> bool:
        safe_key = validate_storage_key(storage_key)
        try:
            self._client.delete_object(Bucket=self.bucket_name, Key=safe_key)
            return True
        except Exception as exc:
            raise StorageError(f"R2 deletion failed: {type(exc).__name__}") from exc

    def exists(self, storage_key: str) -> bool:
        safe_key = validate_storage_key(storage_key)
        try:
            self._client.head_object(Bucket=self.bucket_name, Key=safe_key)
            return True
        except Exception:
            return False


class NeonDocumentStorage:
    """PostgreSQL BYTEA / SQLite LargeBinary document blob storage using shared session pool."""

    provider_name = "neon_db"

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None,
        *,
        max_bytes: int = MAX_UPLOAD_FILE_BYTES,
        max_concurrent_transfers: int = 2,
    ) -> None:
        if session_factory is None:
            raise StorageConfigError(
                "Neon PostgreSQL document storage requires a configured DATABASE_URL and healthy database session."
            )
        if isinstance(max_concurrent_transfers, bool) or max_concurrent_transfers < 1:
            raise ValueError("'max_concurrent_transfers' must be >= 1.")
        self._session_factory = session_factory
        self.max_bytes = int(max_bytes)
        self._transfer_semaphore = threading.BoundedSemaphore(max_concurrent_transfers)

    def put_bytes(self, storage_key: str, data: bytes, content_type: str | None = None) -> str:
        safe_key = validate_storage_key(storage_key)
        if not isinstance(data, (bytes, bytearray)):
            raise InvalidUploadError("Stored payload must be raw bytes.")
        raw = bytes(data)
        if len(raw) == 0:
            raise InvalidUploadError("Cannot store empty (0-byte) document payload.")
        if len(raw) > self.max_bytes:
            raise UploadTooLargeError(
                f"Document size ({len(raw)} bytes) exceeds maximum limit ({self.max_bytes} bytes)."
            )

        checksum = compute_sha256_hex(raw)
        resolved_type = (content_type or "application/octet-stream").strip()[:255]

        with self._transfer_semaphore:
            with self._session_factory() as session:
                try:
                    session.add(
                        DocumentBlob(
                            storage_key=safe_key,
                            content_bytes=raw,
                            content_type=resolved_type,
                            file_size=len(raw),
                            checksum_sha256=checksum,
                        )
                    )
                    session.commit()
                except IntegrityError as exc:
                    session.rollback()
                    raise StorageError("Duplicate document storage key already exists.") from exc
                except SQLAlchemyError as exc:
                    session.rollback()
                    raise StorageError(f"Database blob write failed: {type(exc).__name__}") from exc
        return safe_key

    def get_bytes(self, storage_key: str) -> bytes:
        safe_key = validate_storage_key(storage_key)
        with self._transfer_semaphore:
            with self._session_factory() as session:
                try:
                    row = session.execute(
                        select(DocumentBlob.content_bytes, DocumentBlob.checksum_sha256).where(
                            DocumentBlob.storage_key == safe_key
                        )
                    ).first()
                except SQLAlchemyError as exc:
                    raise StorageError(f"Database blob read failed: {type(exc).__name__}") from exc

        if row is None:
            raise FileNotFoundError(f"Stored object not found for key {safe_key!r}.")

        raw = bytes(row[0])
        expected_checksum = str(row[1])
        actual_checksum = compute_sha256_hex(raw)
        if not hmac.compare_digest(actual_checksum.encode("ascii"), expected_checksum.encode("ascii")):
            raise StorageError("Stored document bytes failed SHA-256 integrity verification.")
        return raw

    def delete_object(self, storage_key: str, *, session: Session | None = None) -> bool:
        """Delete binary blob row by key; joins caller transaction if `session` is provided."""
        safe_key = validate_storage_key(storage_key)
        if session is not None:
            try:
                res = session.execute(
                    delete(DocumentBlob).where(DocumentBlob.storage_key == safe_key)
                )
                return bool(res.rowcount and res.rowcount > 0)
            except SQLAlchemyError as exc:
                raise StorageError(f"Database blob deletion failed: {type(exc).__name__}") from exc

        with self._session_factory() as own_session:
            try:
                res = own_session.execute(
                    delete(DocumentBlob).where(DocumentBlob.storage_key == safe_key)
                )
                own_session.commit()
                return bool(res.rowcount and res.rowcount > 0)
            except SQLAlchemyError as exc:
                own_session.rollback()
                raise StorageError(f"Database blob deletion failed: {type(exc).__name__}") from exc

    def exists(self, storage_key: str) -> bool:
        safe_key = validate_storage_key(storage_key)
        with self._session_factory() as session:
            try:
                hit = session.scalar(
                    select(1).select_from(DocumentBlob).where(DocumentBlob.storage_key == safe_key)
                )
                return hit is not None
            except SQLAlchemyError as exc:
                raise StorageError(f"Database blob existence check failed: {type(exc).__name__}") from exc

    def link_document(self, storage_key: str, document_id: uuid.UUID) -> None:
        safe_key = validate_storage_key(storage_key)
        with self._session_factory() as session:
            try:
                session.execute(
                    update(DocumentBlob)
                    .where(DocumentBlob.storage_key == safe_key)
                    .values(document_id=document_id)
                )
                session.commit()
            except SQLAlchemyError:
                session.rollback()


def content_type_for_extension(file_type: str) -> str:
    """Return canonical MIME type for validated upload extension."""
    mapping = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "txt": "text/plain; charset=utf-8",
    }
    return mapping.get(file_type, "application/octet-stream")
