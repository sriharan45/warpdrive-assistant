"""Bounded lazy per-employee DB engine & Mem0 router with single-flight locking (Phase 34)."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import logging
import threading
import uuid

from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from backend.config import BackendSettings
from backend.database import normalize_database_url
from backend.memory_service import EmployeeMemoryService, Mem0EmployeeMemoryService
from backend.models import EmployeeTenantDatabase, User
from backend.tenant_crypto import decrypt_tenant_uri
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION, apply_tenant_migrations

logger = logging.getLogger("tinylm.backend")


class TenantAccessSuspendedError(PermissionError):
    """Raised when a suspended employee attempts to access their private tenant database."""


class TenantNotProvisionedError(RuntimeError):
    """Raised when an employee's dedicated tenant database is not yet ready."""


@dataclass
class TenantClients:
    """Bound per-tenant SQLAlchemy session factory and Mem0 permanent memory client."""

    employee_id: str
    engine: Engine
    session_factory: sessionmaker[Session]
    memory_service: EmployeeMemoryService | None
    uri_fingerprint: str

    def close(self) -> None:
        if self.memory_service is not None and hasattr(self.memory_service, "close"):
            try:
                self.memory_service.close()
            except Exception as exc:
                logger.warning("Failed closing tenant Mem0 pool: %s", type(exc).__name__)
        try:
            self.engine.dispose()
        except Exception as exc:
            logger.warning("Failed disposing tenant SQLAlchemy engine: %s", type(exc).__name__)


class TenantClientManager:
    """Thread-safe bounded LRU cache routing authenticated employees with per-employee single-flight locks."""

    def __init__(
        self,
        *,
        settings: BackendSettings,
        max_cached_clients: int | None = None,
        tenant_memory_factory: Callable[[str, str, BackendSettings], EmployeeMemoryService | None] | None = None,
    ) -> None:
        self._settings = settings
        self._max_cached = max(
            1,
            int(max_cached_clients if max_cached_clients is not None else settings.tenant_pool_max_cached_clients),
        )
        self._tenant_memory_factory = tenant_memory_factory
        self._lock = threading.Lock()
        self._employee_locks: dict[str, threading.RLock] = {}
        self._cache: OrderedDict[str, TenantClients] = OrderedDict()

    def __repr__(self) -> str:
        with self._lock:
            count = len(self._cache)
        return f"TenantClientManager(cached={count}, max_cached={self._max_cached})"

    @property
    def cached_count(self) -> int:
        with self._lock:
            return len(self._cache)

    def _get_employee_lock(self, emp_key: str) -> threading.RLock:
        with self._lock:
            lock = self._employee_locks.get(emp_key)
            if lock is None:
                lock = threading.RLock()
                self._employee_locks[emp_key] = lock
            return lock

    def _create_tenant_engine(self, raw_uri: str) -> Engine:
        normalized = normalize_database_url(raw_uri)
        if normalized.startswith("sqlite"):
            engine = create_engine(
                normalized,
                future=True,
                connect_args={"check_same_thread": False},
            )

            @event.listens_for(engine, "connect")
            def _sqlite_fk(dbapi_conn, _record) -> None:
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()

            return engine

        return create_engine(
            normalized,
            future=True,
            pool_pre_ping=True,
            pool_recycle=300,
            pool_size=max(1, int(self._settings.tenant_db_pool_size)),
            max_overflow=max(0, int(self._settings.tenant_db_max_overflow)),
        )

    def _build_memory_service(self, raw_uri: str, employee_id: str) -> EmployeeMemoryService | None:
        if self._tenant_memory_factory is not None:
            return self._tenant_memory_factory(raw_uri, employee_id, self._settings)
        if not self._settings.memory_enabled:
            return None

        lowered = normalize_database_url(raw_uri).lower()
        if not lowered.startswith("postgresql"):
            return None
        if not (self._settings.gemini_api_key or "").strip():
            return None
        return Mem0EmployeeMemoryService.from_database_url(
            database_url=raw_uri,
            settings=self._settings,
        )

    def _open_clients(self, *, employee_id: str, raw_uri: str, ensure_schema: bool) -> TenantClients:
        engine = self._create_tenant_engine(raw_uri)
        try:
            if ensure_schema:
                apply_tenant_migrations(raw_uri, engine=engine)
            session_factory = sessionmaker(
                bind=engine,
                class_=Session,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
            mem_service = self._build_memory_service(raw_uri, employee_id)
            fingerprint = hashlib.sha256(raw_uri.encode("utf-8")).hexdigest()
            return TenantClients(
                employee_id=employee_id,
                engine=engine,
                session_factory=session_factory,
                memory_service=mem_service,
                uri_fingerprint=fingerprint,
            )
        except Exception:
            engine.dispose()
            raise

    def resolve_for_employee(
        self,
        control_session: Session,
        *,
        employee_id: str | uuid.UUID,
        allow_suspended: bool = False,
    ) -> TenantClients:
        """Resolve bounded DB/Mem0 clients exclusively for the authenticated employee using single-flight locking."""
        emp_uuid = uuid.UUID(str(employee_id).strip())
        emp_key = str(emp_uuid)
        emp_lock = self._get_employee_lock(emp_key)

        with emp_lock:
            user = control_session.scalar(select(User).where(User.id == emp_uuid))
            if user is None or (not user.is_active and not allow_suspended):
                self._evict_locked(emp_key)
                raise TenantAccessSuspendedError("Account is inactive or suspended.")

            tenant = control_session.scalar(
                select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == emp_uuid)
            )
            if tenant is None:
                raise TenantNotProvisionedError("Tenant database has not been provisioned for this account.")
            if tenant.access_status != "active" and not allow_suspended:
                self._evict_locked(emp_key)
                raise TenantAccessSuspendedError("Tenant database access is suspended.")
            if tenant.provisioning_status != "ready" or not tenant.encrypted_connection_uri:
                raise TenantNotProvisionedError(
                    f"Tenant database is not ready (status={tenant.provisioning_status})."
                )

            raw_uri = decrypt_tenant_uri(
                tenant.encrypted_connection_uri,
                encryption_key=self._settings.tenant_secret_encryption_key,
                employee_id=emp_uuid,
            )
            fingerprint = hashlib.sha256(raw_uri.encode("utf-8")).hexdigest()

            with self._lock:
                existing = self._cache.get(emp_key)
                if existing is not None and existing.uri_fingerprint == fingerprint:
                    self._cache.move_to_end(emp_key)
                    return existing

            ensure_schema = tenant.schema_version != LATEST_TENANT_SCHEMA_VERSION
            fresh_clients = self._open_clients(
                employee_id=emp_key,
                raw_uri=raw_uri,
                ensure_schema=ensure_schema,
            )
            if ensure_schema:
                tenant.schema_version = LATEST_TENANT_SCHEMA_VERSION
                control_session.flush()

            evicted: list[TenantClients] = []
            with self._lock:
                prior = self._cache.pop(emp_key, None)
                if prior is not None:
                    evicted.append(prior)
                self._cache[emp_key] = fresh_clients
                while len(self._cache) > self._max_cached:
                    _, old_client = self._cache.popitem(last=False)
                    evicted.append(old_client)

            for old in evicted:
                old.close()

            return fresh_clients

    def _evict_locked(self, emp_key: str) -> None:
        with self._lock:
            prior = self._cache.pop(emp_key, None)
        if prior is not None:
            prior.close()

    def evict_tenant(self, employee_id: str | uuid.UUID) -> None:
        """Close and evict cached engine/Mem0 clients serialized behind the employee lock."""
        emp_key = str(uuid.UUID(str(employee_id).strip()))
        emp_lock = self._get_employee_lock(emp_key)
        with emp_lock:
            self._evict_locked(emp_key)

    def close_all(self) -> None:
        """Dispose all cached tenant engines and Mem0 PGVector pools cleanly."""
        with self._lock:
            clients = list(self._cache.values())
            self._cache.clear()
        for c in clients:
            c.close()
