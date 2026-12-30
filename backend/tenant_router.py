"""Bounded lazy per-employee DB engine & Mem0 router with single-flight locking & lease-safe eviction (Phase 34)."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import logging
import threading
import uuid

from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from backend.config import BackendSettings
from backend.database import normalize_database_url
from backend.local_memory_service import LocalTenantEmployeeMemoryService
from backend.memory_service import EmployeeMemoryService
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
    """Bound per-tenant SQLAlchemy session factory and local permanent memory client with active lease tracking."""

    employee_id: str
    engine: Engine
    session_factory: sessionmaker[Session]
    memory_service: EmployeeMemoryService | None
    uri_fingerprint: str
    active_uses: int = 0
    retired: bool = False
    _close_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    _closed: bool = field(default=False, repr=False, compare=False)

    @property
    def is_closed(self) -> bool:
        with self._close_lock:
            return self._closed

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        if self.memory_service is not None and hasattr(self.memory_service, "close"):
            try:
                self.memory_service.close()
            except Exception as exc:
                logger.warning("Failed closing tenant memory service: %s", type(exc).__name__)
        try:
            self.engine.dispose()
        except Exception as exc:
            logger.warning("Failed disposing tenant SQLAlchemy engine: %s", type(exc).__name__)


class TenantClientManager:
    """Thread-safe bounded LRU cache routing authenticated employees with single-flight & active-lease safety."""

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

    def _build_memory_service(
        self,
        raw_uri: str,
        employee_id: str,
        session_factory: sessionmaker[Session],
    ) -> EmployeeMemoryService | None:
        # Preserve the injection seam for isolated tests; the production default is local-only.
        if self._tenant_memory_factory is not None:
            return self._tenant_memory_factory(raw_uri, employee_id, self._settings)
        if not self._settings.memory_enabled:
            return None
        return LocalTenantEmployeeMemoryService(
            session_factory=session_factory,
            default_top_k=self._settings.memory_top_k,
            default_min_score=self._settings.memory_min_score,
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
            mem_service = self._build_memory_service(raw_uri, employee_id, session_factory)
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

    def _resolve_internal(
        self,
        control_session: Session,
        *,
        employee_id: str | uuid.UUID,
        allow_suspended: bool = False,
        acquire_lease: bool = False,
    ) -> TenantClients:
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
                if existing is not None and not existing.retired and existing.uri_fingerprint == fingerprint:
                    self._cache.move_to_end(emp_key)
                    if acquire_lease:
                        existing.active_uses += 1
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

            to_close_now: list[TenantClients] = []
            with self._lock:
                prior = self._cache.pop(emp_key, None)
                if prior is not None:
                    prior.retired = True
                    if prior.active_uses == 0:
                        to_close_now.append(prior)
                if acquire_lease:
                    fresh_clients.active_uses = 1
                self._cache[emp_key] = fresh_clients
                while len(self._cache) > self._max_cached:
                    # Prefer evicting an idle entry first so active in-flight tenants stay cached if possible.
                    victim_key = next(
                        (k for k, v in self._cache.items() if k != emp_key and v.active_uses == 0),
                        None,
                    )
                    if victim_key is None:
                        oldest_key, oldest_val = next(iter(self._cache.items()))
                        if oldest_key == emp_key and len(self._cache) > 1:
                            # Skip self if only other entries exist
                            keys = list(self._cache.keys())
                            victim_key = keys[1]
                        else:
                            victim_key = oldest_key
                    old_client = self._cache.pop(victim_key)
                    old_client.retired = True
                    if old_client.active_uses == 0:
                        to_close_now.append(old_client)

            for old in to_close_now:
                old.close()

            return fresh_clients

    def resolve_for_employee(
        self,
        control_session: Session,
        *,
        employee_id: str | uuid.UUID,
        allow_suspended: bool = False,
    ) -> TenantClients:
        """Resolve bounded DB/Mem0 clients exclusively for the authenticated employee."""
        return self._resolve_internal(
            control_session,
            employee_id=employee_id,
            allow_suspended=allow_suspended,
            acquire_lease=False,
        )

    @contextmanager
    def lease_for_employee(
        self,
        control_session: Session,
        *,
        employee_id: str | uuid.UUID,
        allow_suspended: bool = False,
    ) -> Iterator[TenantClients]:
        """Acquire an active-use lease protecting tenant engines/pools from premature LRU disposal."""
        client = self._resolve_internal(
            control_session,
            employee_id=employee_id,
            allow_suspended=allow_suspended,
            acquire_lease=True,
        )
        try:
            yield client
        finally:
            should_close = False
            with self._lock:
                if client.active_uses > 0:
                    client.active_uses -= 1
                if client.retired and client.active_uses == 0:
                    should_close = True
            if should_close:
                client.close()

    def _evict_locked(self, emp_key: str) -> None:
        should_close = False
        with self._lock:
            prior = self._cache.pop(emp_key, None)
            if prior is not None:
                prior.retired = True
                should_close = prior.active_uses == 0
        if prior is not None and should_close:
            prior.close()

    def evict_tenant(self, employee_id: str | uuid.UUID) -> None:
        """Evict cached engine/Mem0 clients behind employee lock; defers close until active leases finish."""
        emp_key = str(uuid.UUID(str(employee_id).strip()))
        emp_lock = self._get_employee_lock(emp_key)
        with emp_lock:
            self._evict_locked(emp_key)

    def close_all(self) -> None:
        """Retire all cached clients and defer disposal until active leases finish."""
        to_close: list[TenantClients] = []
        with self._lock:
            clients = list(self._cache.values())
            self._cache.clear()
            for client in clients:
                client.retired = True
                if client.active_uses == 0:
                    to_close.append(client)
        # Active lease holders close their retired client in lease_for_employee's
        # finally block after the final reference is released.
        for client in to_close:
            client.close()
