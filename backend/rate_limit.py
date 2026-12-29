"""Atomic database-backed distributed sliding-window rate limiters (Phase 52)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
import threading

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.models import SecurityRateLimitEvent
from backend.security import ensure_utc


logger = logging.getLogger("tinylm.security")


class RateLimitUnavailableError(RuntimeError):
    """Raised when the distributed rate-limiter database cannot be queried safely."""


def _normalize_bucket_key(raw_key: str) -> str:
    cleaned = str(raw_key or "").strip()
    if not cleaned:
        raise ValueError("Rate-limit bucket key cannot be empty.")
    if len(cleaned) <= 256:
        return cleaned
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    return f"{cleaned[:180]}:{digest}"


def _pg_lock_id(bucket_key: str) -> int:
    digest = hashlib.blake2b(f"rl:{bucket_key}".encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def _prune_expired_events(session: Session, bucket_key: str, now: datetime) -> None:
    session.execute(
        delete(SecurityRateLimitEvent).where(
            SecurityRateLimitEvent.bucket_key == bucket_key,
            SecurityRateLimitEvent.expires_at <= now,
        )
    )


def _acquire_bucket_lock(session: Session, bucket_key: str) -> None:
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": _pg_lock_id(bucket_key)})


class _DatabaseRateLimiterMixin:
    """Shared transactional DB sliding-window helper for PostgreSQL and SQLite."""

    def __init__(
        self,
        *,
        window_seconds: int,
        session_factory_provider: Callable[[], sessionmaker[Session] | None] | sessionmaker[Session] | None = None,
        fallback_in_memory_only_when_unconfigured: bool = True,
    ) -> None:
        if isinstance(window_seconds, bool) or not isinstance(window_seconds, int) or window_seconds < 1:
            raise ValueError("'window_seconds' must be a positive integer.")
        self.window_seconds = window_seconds
        if callable(session_factory_provider) and not isinstance(session_factory_provider, sessionmaker):
            self._factory_provider = session_factory_provider
        else:
            fixed_factory = session_factory_provider
            self._factory_provider = lambda: fixed_factory
        self._fallback_allowed = fallback_in_memory_only_when_unconfigured
        self._mem_lock = threading.Lock()
        self._global_cleanup_counter = 0

    def _get_session_factory(self) -> sessionmaker[Session] | None:
        try:
            factory = self._factory_provider()
        except SQLAlchemyError as exc:
            logger.warning("Distributed rate-limiter factory provider error: %s", type(exc).__name__)
            raise RateLimitUnavailableError(
                "Security rate limiter database is temporarily unavailable."
            ) from exc
        if factory is None and not self._fallback_allowed:
            raise RateLimitUnavailableError("Rate limiter database is unavailable.")
        return factory

    def _run_db_op(self, bucket_key: str, fn):
        factory = self._get_session_factory()
        if factory is None:
            return None

        now = datetime.now(timezone.utc)
        self._global_cleanup_counter += 1
        prune_all = (self._global_cleanup_counter % 50) == 0

        with self._mem_lock:
            session: Session | None = None
            try:
                # Session creation can itself fail (for example, during pool checkout).
                # Keep it inside the guarded block so acquisition errors also fail closed.
                session = factory()
                _acquire_bucket_lock(session, bucket_key)
                _prune_expired_events(session, bucket_key, now)
                if prune_all:
                    session.execute(
                        delete(SecurityRateLimitEvent).where(SecurityRateLimitEvent.expires_at <= now)
                    )
                result = fn(session, bucket_key, now)
                session.commit()
                return result
            except SQLAlchemyError as exc:
                if session is not None:
                    try:
                        session.rollback()
                    except SQLAlchemyError as rollback_exc:
                        logger.warning(
                            "Distributed rate-limiter rollback error: %s",
                            type(rollback_exc).__name__,
                        )
                logger.warning("Distributed rate-limiter DB error: %s", type(exc).__name__)
                raise RateLimitUnavailableError("Security rate limiter database is temporarily unavailable.") from exc
            finally:
                if session is not None:
                    try:
                        session.close()
                    except SQLAlchemyError as close_exc:
                        logger.warning(
                            "Distributed rate-limiter session close error: %s",
                            type(close_exc).__name__,
                        )
                        raise RateLimitUnavailableError(
                            "Security rate limiter database is temporarily unavailable."
                        ) from close_exc


class DistributedSlidingWindowLimiter(_DatabaseRateLimiterMixin):
    """Database-backed sliding-window request limiter shared across app processes."""

    def __init__(
        self,
        max_requests: int = 20,
        window_seconds: int = 60,
        session_factory_provider: Callable[[], sessionmaker[Session] | None] | sessionmaker[Session] | None = None,
        fallback_in_memory_only_when_unconfigured: bool = True,
    ) -> None:
        if isinstance(max_requests, bool) or not isinstance(max_requests, int) or max_requests < 1:
            raise ValueError("'max_requests' must be a positive integer.")
        self.max_requests = max_requests
        super().__init__(
            window_seconds=window_seconds,
            session_factory_provider=session_factory_provider,
            fallback_in_memory_only_when_unconfigured=fallback_in_memory_only_when_unconfigured,
        )
        self._mem_requests: dict[str, list[datetime]] = {}

    def allow_request(self, key: str) -> tuple[bool, int]:
        """Atomically consume one slot if below `max_requests`; return `(allowed, retry_after_sec)`."""
        bucket_key = _normalize_bucket_key(key)

        def _op(session: Session, bkey: str, now: datetime) -> tuple[bool, int]:
            active_count = int(
                session.scalar(
                    select(func.count())
                    .select_from(SecurityRateLimitEvent)
                    .where(
                        SecurityRateLimitEvent.bucket_key == bkey,
                        SecurityRateLimitEvent.expires_at > now,
                    )
                )
                or 0
            )
            if active_count >= self.max_requests:
                oldest_exp = session.scalar(
                    select(func.min(SecurityRateLimitEvent.expires_at)).where(
                        SecurityRateLimitEvent.bucket_key == bkey,
                        SecurityRateLimitEvent.expires_at > now,
                    )
                )
                if oldest_exp is None:
                    return False, self.window_seconds
                delta = ensure_utc(oldest_exp) - now
                return False, max(1, int(math.ceil(delta.total_seconds())))

            session.add(
                SecurityRateLimitEvent(
                    bucket_key=bkey,
                    created_at=now,
                    expires_at=now + timedelta(seconds=self.window_seconds),
                )
            )
            return True, 0

        db_res = self._run_db_op(bucket_key, _op)
        if db_res is not None:
            return db_res

        now = datetime.now(timezone.utc)
        with self._mem_lock:
            items = [ts for ts in self._mem_requests.get(bucket_key, []) if ts > now]
            if len(items) >= self.max_requests:
                retry_after = max(1, int(math.ceil((items[0] - now).total_seconds())))
                self._mem_requests[bucket_key] = items
                return False, retry_after
            items.append(now + timedelta(seconds=self.window_seconds))
            self._mem_requests[bucket_key] = items
            return True, 0


class DistributedLoginRateLimiter(_DatabaseRateLimiterMixin):
    """Database-backed failed-attempt limiter for login, MFA, and activation endpoints."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 300,
        session_factory_provider: Callable[[], sessionmaker[Session] | None] | sessionmaker[Session] | None = None,
        fallback_in_memory_only_when_unconfigured: bool = True,
    ) -> None:
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise ValueError("'max_attempts' must be a positive integer.")
        self.max_attempts = max_attempts
        super().__init__(
            window_seconds=window_seconds,
            session_factory_provider=session_factory_provider,
            fallback_in_memory_only_when_unconfigured=fallback_in_memory_only_when_unconfigured,
        )
        self._mem_failures: dict[str, list[datetime]] = {}

    def is_blocked(self, key: str) -> bool:
        bucket_key = _normalize_bucket_key(key)

        def _op(session: Session, bkey: str, now: datetime) -> bool:
            active_count = int(
                session.scalar(
                    select(func.count())
                    .select_from(SecurityRateLimitEvent)
                    .where(
                        SecurityRateLimitEvent.bucket_key == bkey,
                        SecurityRateLimitEvent.expires_at > now,
                    )
                )
                or 0
            )
            return active_count >= self.max_attempts

        db_res = self._run_db_op(bucket_key, _op)
        if db_res is not None:
            return db_res

        now = datetime.now(timezone.utc)
        with self._mem_lock:
            items = [ts for ts in self._mem_failures.get(bucket_key, []) if ts > now]
            self._mem_failures[bucket_key] = items
            return len(items) >= self.max_attempts

    def record_failure(self, key: str) -> int:
        bucket_key = _normalize_bucket_key(key)

        def _op(session: Session, bkey: str, now: datetime) -> int:
            session.add(
                SecurityRateLimitEvent(
                    bucket_key=bkey,
                    created_at=now,
                    expires_at=now + timedelta(seconds=self.window_seconds),
                )
            )
            session.flush()
            active_count = int(
                session.scalar(
                    select(func.count())
                    .select_from(SecurityRateLimitEvent)
                    .where(
                        SecurityRateLimitEvent.bucket_key == bkey,
                        SecurityRateLimitEvent.expires_at > now,
                    )
                )
                or 0
            )
            return active_count

        db_res = self._run_db_op(bucket_key, _op)
        if db_res is not None:
            return db_res

        now = datetime.now(timezone.utc)
        with self._mem_lock:
            items = [ts for ts in self._mem_failures.get(bucket_key, []) if ts > now]
            items.append(now + timedelta(seconds=self.window_seconds))
            self._mem_failures[bucket_key] = items
            return len(items)

    def reset(self, key: str) -> None:
        bucket_key = _normalize_bucket_key(key)

        def _op(session: Session, bkey: str, _now: datetime) -> bool:
            session.execute(
                delete(SecurityRateLimitEvent).where(SecurityRateLimitEvent.bucket_key == bkey)
            )
            return True

        db_res = self._run_db_op(bucket_key, _op)
        if db_res is not None:
            return

        with self._mem_lock:
            self._mem_failures.pop(bucket_key, None)


def prune_expired_rate_limit_events(session: Session, *, now: datetime | None = None) -> int:
    """Explicit bounded retention cleanup helper deleting expired rate-limit entries."""
    current = now or datetime.now(timezone.utc)
    res = session.execute(
        delete(SecurityRateLimitEvent).where(SecurityRateLimitEvent.expires_at <= current)
    )
    return int(res.rowcount or 0)
