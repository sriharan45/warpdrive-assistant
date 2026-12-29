"""Durable invitation delivery outbox with encrypted tokens and bounded retry (Phase 90)."""
from __future__ import annotations

from datetime import timedelta
import logging
import threading
from typing import Callable
import uuid

from sqlalchemy import or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.email_service import InvitationDeliveryMessage, InvitationDeliveryProvider
from backend.models import Invitation, InvitationDeliveryJob, utcnow
from backend.security import ensure_utc
from backend.tenant_crypto import decrypt_invitation_token

logger = logging.getLogger("tinylm.backend")


def _commit_or_rollback(session: Session) -> bool:
    """Commit worker state or roll back safely when the database is unavailable."""
    try:
        session.commit()
        return True
    except SQLAlchemyError as exc:
        try:
            session.rollback()
        except SQLAlchemyError:
            pass
        logger.warning("Invitation delivery state commit failed: %s", type(exc).__name__)
        return False


class InvitationDeliveryDispatcher:
    """Bounded background worker; claims jobs atomically and never logs token or recipient data."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        provider: InvitationDeliveryProvider,
        encryption_key: str | None,
        frontend_base_url: str,
        poll_interval_seconds: float = 15.0,
        max_attempts: int = 5,
        lease_seconds: int = 120,
        batch_limit: int = 10,
    ) -> None:
        self._session_factory = session_factory
        self._provider = provider
        self._encryption_key = encryption_key
        self._frontend_base_url = frontend_base_url.rstrip("/")
        self._poll_interval = max(0.25, float(poll_interval_seconds))
        self._max_attempts = max(1, min(int(max_attempts), 10))
        self._lease_seconds = max(5, int(lease_seconds))
        self._batch_limit = max(1, min(int(batch_limit), 100))
        self._stop_event = threading.Event()
        self._wake_condition = threading.Condition()
        self._wake_generation = 0
        self._thread: threading.Thread | None = None
        self._lifecycle_lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def wake(self) -> None:
        # A generation counter preserves a wake that arrives at any point,
        # including while a delivery batch is running.
        with self._wake_condition:
            self._wake_generation += 1
            self._wake_condition.notify_all()

    def _claim(self, session: Session, job_id: uuid.UUID, now) -> bool:
        stale_before = now - timedelta(seconds=self._lease_seconds)
        current = session.get(InvitationDeliveryJob, job_id)
        if (
            current is not None
            and current.status == "in_progress"
            and (current.locked_at is None or ensure_utc(current.locked_at) < ensure_utc(stale_before))
            and int(current.attempts) >= self._max_attempts
        ):
            current.status = "failed"
            current.encrypted_token = ""
            current.last_error = "attempts_exhausted"
            current.locked_at = None
            current.next_retry_at = None
            current.updated_at = now
            if not _commit_or_rollback(session):
                return False
            return False
        result = session.execute(
            update(InvitationDeliveryJob)
            .where(
                InvitationDeliveryJob.id == job_id,
                InvitationDeliveryJob.attempts < self._max_attempts,
                or_(
                    (
                        InvitationDeliveryJob.status.in_(("pending", "failed"))
                        & (
                            InvitationDeliveryJob.next_retry_at.is_(None)
                            | (InvitationDeliveryJob.next_retry_at <= now)
                        )
                    ),
                    (InvitationDeliveryJob.status == "in_progress")
                    & (
                        InvitationDeliveryJob.locked_at.is_(None)
                        | (InvitationDeliveryJob.locked_at < stale_before)
                    ),
                ),
            )
            .values(
                status="in_progress",
                locked_at=now,
                attempts=InvitationDeliveryJob.attempts + 1,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if int(result.rowcount or 0) != 1:
            return False
        return _commit_or_rollback(session)

    def _deliver(self, job_id: uuid.UUID) -> bool:
        # Read and validate the payload in a short-lived DB session. Never hold a
        # connection or transaction open while calling an external delivery provider.
        with self._session_factory() as session:
            job = session.get(InvitationDeliveryJob, job_id)
            if job is None or job.status != "in_progress":
                return False
            invitation = session.get(Invitation, job.invitation_id)
            if (
                invitation is None
                or invitation.accepted_at is not None
                or invitation.revoked_at is not None
                or ensure_utc(invitation.expires_at) <= utcnow()
            ):
                job.status = "failed"
                job.encrypted_token = ""
                job.last_error = "invitation_inactive"
                job.next_retry_at = None
                job.locked_at = None
                job.updated_at = utcnow()
                if not _commit_or_rollback(session):
                    return False
                return False

            encrypted_token = job.encrypted_token
            invitation_id = job.invitation_id
            recipient_email = job.recipient_email
            invited_by_email = job.invited_by_email
            expires_at = invitation.expires_at
            claimed_attempts = int(job.attempts)
            claimed_locked_at = job.locked_at

        try:
            raw_token = decrypt_invitation_token(
                encrypted_token,
                key_material=self._encryption_key,
                invitation_id=invitation_id,
            )
            message = InvitationDeliveryMessage(
                recipient_email=recipient_email,
                invitation_url=f"{self._frontend_base_url}/invite?token={raw_token}",
                expires_at=expires_at,
                invited_by_email=invited_by_email,
                # Stable across retries so providers with idempotency support can
                # suppress duplicate sends after an ambiguous network outcome.
                idempotency_key=str(invitation_id),
            )
            delivery_result = self._provider.send_invitation(message)
            if not delivery_result.delivered:
                raise RuntimeError("provider_not_delivered")
        except Exception as exc:
            with self._session_factory() as session:
                job = session.get(InvitationDeliveryJob, job_id)
                # A recovered lease may already belong to another worker. The
                # stale worker must not overwrite that worker's newer state.
                if (
                    job is None
                    or job.status != "in_progress"
                    or int(job.attempts) != claimed_attempts
                    or job.locked_at != claimed_locked_at
                ):
                    return False
                now = utcnow()
                job.status = "failed"
                job.last_error = type(exc).__name__[:80]
                job.locked_at = None
                job.updated_at = now
                job.next_retry_at = (
                    now + timedelta(seconds=min(3600, 30 * (2 ** max(0, claimed_attempts - 1))))
                    if claimed_attempts < self._max_attempts
                    else None
                )
                if claimed_attempts >= self._max_attempts:
                    job.encrypted_token = ""
                if not _commit_or_rollback(session):
                    return False
            logger.warning("Invitation delivery attempt failed: %s", type(exc).__name__)
            return False

        with self._session_factory() as session:
            job = session.get(InvitationDeliveryJob, job_id)
            # Do not let a worker whose lease was recovered mark another
            # worker's delivery attempt as complete.
            if (
                job is None
                or job.status != "in_progress"
                or int(job.attempts) != claimed_attempts
                or job.locked_at != claimed_locked_at
            ):
                return False
            now = utcnow()
            job.status = "delivered"
            job.delivered_at = now
            job.encrypted_token = ""
            job.last_error = None
            job.next_retry_at = None
            job.locked_at = None
            job.updated_at = now
            return _commit_or_rollback(session)

    def run_once(self) -> dict[str, int]:
        # A missing key is a configuration outage, not a delivery attempt.
        # Do not claim jobs or consume their retry budget when tokens cannot
        # possibly be decrypted; leave them pending for recovery after config.
        if not self._encryption_key:
            logger.error("Invitation delivery paused: encryption key is not configured")
            return {"checked": 0, "delivered": 0, "failed": 0, "skipped": 0}

        now = utcnow()
        with self._session_factory() as session:
            candidates = session.scalars(
                select(InvitationDeliveryJob.id)
                .where(
                    or_(
                        (
                            (InvitationDeliveryJob.attempts < self._max_attempts)
                            & InvitationDeliveryJob.status.in_(("pending", "failed"))
                            & (
                                InvitationDeliveryJob.next_retry_at.is_(None)
                                | (InvitationDeliveryJob.next_retry_at <= now)
                            )
                        ),
                        (InvitationDeliveryJob.status == "in_progress")
                        & (
                            InvitationDeliveryJob.locked_at.is_(None)
                            | (InvitationDeliveryJob.locked_at < now - timedelta(seconds=self._lease_seconds))
                        ),
                    )
                )
                .order_by(InvitationDeliveryJob.created_at.asc())
                .limit(self._batch_limit)
            ).all()

        summary = {"checked": len(candidates), "delivered": 0, "failed": 0, "skipped": 0}
        for job_id in candidates:
            try:
                with self._session_factory() as claim_session:
                    if not self._claim(claim_session, job_id, utcnow()):
                        summary["skipped"] += 1
                        continue
                if self._deliver(job_id):
                    summary["delivered"] += 1
                else:
                    summary["failed"] += 1
            except SQLAlchemyError as exc:
                # Isolate one job's database outage so later candidates still run.
                summary["failed"] += 1
                logger.warning("Invitation delivery job database operation failed: %s", type(exc).__name__)
        return summary

    def _loop(self) -> None:
        # Start with a sentinel so the worker performs an initial poll. A
        # monotonically increasing generation avoids clearing a wake that
        # races with the boundary between waiting and processing a batch.
        observed_generation = -1
        while not self._stop_event.is_set():
            with self._wake_condition:
                self._wake_condition.wait_for(
                    lambda: self._stop_event.is_set()
                    or self._wake_generation != observed_generation,
                    timeout=self._poll_interval,
                )
                if self._stop_event.is_set():
                    break
                observed_generation = self._wake_generation
            try:
                self.run_once()
            except Exception as exc:
                logger.warning("Invitation delivery dispatcher tick failed: %s", type(exc).__name__)

    def start(self) -> None:
        # Serialize lifecycle transitions: simultaneous callers must not both
        # observe an absent/dead worker and create separate dispatcher threads.
        with self._lifecycle_lock:
            if self.is_running:
                return
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._loop,
                name="invitation-delivery-dispatcher",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        with self._lifecycle_lock:
            self._stop_event.set()
            with self._wake_condition:
                self._wake_condition.notify_all()
            thread = self._thread
            if thread is None:
                return
            if thread.is_alive():
                thread.join(timeout=max(0.0, timeout))
            # Keep the live thread reference when shutdown times out. Clearing
            # it would let start() create a second worker while the first runs.
            if not thread.is_alive():
                self._thread = None
