"""Phase 90 durable invitation delivery outbox regressions using isolated SQLite only."""
from __future__ import annotations

from datetime import timedelta
import base64
import os
from pathlib import Path
import tempfile
import threading
import unittest
import uuid

from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from unittest.mock import patch
from sqlalchemy.orm import Session
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.database import create_db_engine, create_session_factory
from backend.email_service import InvitationDeliveryResult
from backend.invitation_delivery_service import InvitationDeliveryDispatcher
from backend.models import Invitation, InvitationDeliveryJob, User, utcnow
from backend.security import hash_password, hash_token, generate_secure_token
from backend.tenant_crypto import _derive_aes_key, decrypt_invitation_token, encrypt_invitation_token

ROOT = Path(__file__).resolve().parent.parent
KEY = "phase90-test-encryption-key-material-at-least-32"


class RecordingProvider:
    provider_name = "test"

    def __init__(self, *, fail_first: bool = False, report_not_delivered: bool = False, on_send=None) -> None:
        self.messages = []
        self.fail_first = fail_first
        self.report_not_delivered = report_not_delivered
        self.on_send = on_send

    def send_invitation(self, message):
        self.messages.append(message)
        if self.on_send is not None:
            self.on_send()
        if self.fail_first and len(self.messages) == 1:
            raise RuntimeError("synthetic provider outage")
        return InvitationDeliveryResult(
            provider_name=self.provider_name,
            delivered=not self.report_not_delivered,
        )


class TestPhase90InvitationDeliveryOutbox(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'phase90.sqlite').as_posix()}"
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        command.upgrade(cfg, "head")
        self.engine = create_db_engine(self.db_url)
        self.factory = create_session_factory(self.engine)
        self.admin_id = uuid.uuid4()
        self.invitation_id = uuid.uuid4()
        raw_token, token_hash = generate_secure_token(32)
        self.raw_token = raw_token
        with self.factory() as session:
            admin = User(
                id=self.admin_id,
                email="admin@phase90.invalid",
                password_hash=hash_password("Phase90AdminPass123!"),
                full_name="Phase 90 Admin",
                role="admin",
            )
            invitation = Invitation(
                id=self.invitation_id,
                email="employee@phase90.invalid",
                token_hash=token_hash,
                invited_by=self.admin_id,
                expires_at=utcnow() + timedelta(hours=24),
            )
            session.add_all([admin, invitation])
            session.flush()
            session.add(
                InvitationDeliveryJob(
                    invitation_id=self.invitation_id,
                    recipient_email=invitation.email,
                    invited_by_email=admin.email,
                    encrypted_token=encrypt_invitation_token(
                        raw_token, key_material=KEY, invitation_id=self.invitation_id
                    ),
                    status="pending",
                    attempts=0,
                )
            )
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()
        self.tmp.cleanup()

    def _dispatcher(self, provider):
        return InvitationDeliveryDispatcher(
            session_factory=self.factory,
            provider=provider,
            encryption_key=KEY,
            frontend_base_url="https://employee.example.invalid",
            poll_interval_seconds=60,
        )

    def test_missing_encryption_key_does_not_consume_retry_budget(self) -> None:
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertIsNotNone(job)
            initial_attempts = job.attempts

        provider = RecordingProvider()
        dispatcher = InvitationDeliveryDispatcher(
            session_factory=self.factory,
            provider=provider,
            encryption_key=None,
            frontend_base_url="https://employee.example.invalid",
            poll_interval_seconds=60,
        )
        summary = dispatcher.run_once()

        self.assertEqual(
            summary,
            {"checked": 0, "delivered": 0, "failed": 0, "skipped": 0},
        )
        self.assertEqual(provider.messages, [])
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.status, "pending")
            self.assertEqual(job.attempts, initial_attempts)
            self.assertIsNone(job.locked_at)

    def test_encrypted_token_is_bound_to_invitation_and_not_stored_plaintext(self) -> None:
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertIsNotNone(job)
            self.assertNotIn(self.raw_token, job.encrypted_token)
            self.assertEqual(
                decrypt_invitation_token(
                    job.encrypted_token, key_material=KEY, invitation_id=self.invitation_id
                ),
                self.raw_token,
            )
        with self.assertRaises(Exception):
            decrypt_invitation_token(
                encrypt_invitation_token(self.raw_token, key_material=KEY, invitation_id=self.invitation_id),
                key_material=KEY,
                invitation_id=uuid.uuid4(),
            )

    def test_invitation_tokens_use_separate_key_domain_and_read_legacy_v1(self) -> None:
        encrypted = encrypt_invitation_token(
            self.raw_token, key_material=KEY, invitation_id=self.invitation_id
        )
        self.assertTrue(encrypted.startswith("aesgcm:invitation:v2:"))
        self.assertEqual(
            decrypt_invitation_token(
                encrypted, key_material=KEY, invitation_id=self.invitation_id
            ),
            self.raw_token,
        )

        # Recreate a pre-Phase-92 v1 ciphertext using the former shared key derivation.
        nonce = os.urandom(12)
        aad = f"invitation:{self.invitation_id}".encode("utf-8")
        ciphertext = AESGCM(_derive_aes_key(KEY)).encrypt(
            nonce, self.raw_token.encode("utf-8"), aad
        )
        legacy = "aesgcm:invitation:v1:" + base64.urlsafe_b64encode(
            nonce + ciphertext
        ).decode("ascii")
        self.assertEqual(
            decrypt_invitation_token(
                legacy, key_material=KEY, invitation_id=self.invitation_id
            ),
            self.raw_token,
        )

    def test_delivery_success_clears_encrypted_token_after_commit(self) -> None:
        provider = RecordingProvider()
        result = self._dispatcher(provider).run_once()
        self.assertEqual(result["delivered"], 1)
        self.assertEqual(len(provider.messages), 1)
        self.assertIn(self.raw_token, provider.messages[0].invitation_url)
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.status, "delivered")
            self.assertEqual(job.encrypted_token, "")
            self.assertIsNotNone(job.delivered_at)

    def test_transient_failure_is_retried_and_provider_false_is_failure(self) -> None:
        provider = RecordingProvider(fail_first=True)
        dispatcher = self._dispatcher(provider)
        first = dispatcher.run_once()
        self.assertEqual(first["failed"], 1)
        first_key = provider.messages[0].idempotency_key
        self.assertEqual(first_key, str(self.invitation_id))
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.status, "failed")
            self.assertEqual(job.attempts, 1)
            self.assertIsNotNone(job.next_retry_at)
            job.next_retry_at = utcnow() - timedelta(seconds=1)
            session.commit()
        second = dispatcher.run_once()
        self.assertEqual(second["delivered"], 1)
        self.assertEqual(provider.messages[1].idempotency_key, first_key)
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.status, "delivered")
            self.assertEqual(job.attempts, 2)

        # A provider's explicit negative result is not treated as successful delivery.
        with self.factory() as session:
            raw, token_hash = generate_secure_token(32)
            inv = Invitation(
                id=uuid.uuid4(),
                email="second@phase90.invalid",
                token_hash=token_hash,
                invited_by=self.admin_id,
                expires_at=utcnow() + timedelta(hours=24),
            )
            session.add(inv)
            session.flush()
            session.add(InvitationDeliveryJob(
                invitation_id=inv.id,
                recipient_email=inv.email,
                invited_by_email="admin@phase90.invalid",
                encrypted_token=encrypt_invitation_token(raw, key_material=KEY, invitation_id=inv.id),
                status="pending",
                attempts=0,
            ))
            session.commit()
        negative = self._dispatcher(RecordingProvider(report_not_delivered=True)).run_once()
        self.assertEqual(negative["failed"], 1)


    def test_claim_commit_failure_rolls_back_and_leaves_job_pending(self) -> None:
        dispatcher = self._dispatcher(RecordingProvider())
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            job_id = job.id
            with patch.object(Session, "commit", side_effect=SQLAlchemyError("synthetic commit failure")):
                claimed = dispatcher._claim(session, job_id, utcnow())
            self.assertFalse(claimed)
        with self.factory() as session:
            job = session.get(InvitationDeliveryJob, job_id)
            self.assertEqual(job.status, "pending")
            self.assertEqual(job.attempts, 0)
            self.assertIsNone(job.locked_at)


    def test_database_failure_for_one_job_does_not_abort_batch(self) -> None:
        with self.factory() as session:
            raw, token_hash = generate_secure_token(32)
            second = Invitation(
                id=uuid.uuid4(),
                email="second-batch@phase90.invalid",
                token_hash=token_hash,
                invited_by=self.admin_id,
                expires_at=utcnow() + timedelta(hours=24),
            )
            session.add(second)
            session.flush()
            session.add(InvitationDeliveryJob(
                invitation_id=second.id,
                recipient_email=second.email,
                invited_by_email="admin@phase90.invalid",
                encrypted_token=encrypt_invitation_token(raw, key_material=KEY, invitation_id=second.id),
                status="pending",
                attempts=0,
            ))
            session.commit()

        provider = RecordingProvider()
        dispatcher = self._dispatcher(provider)
        original_claim = dispatcher._claim
        calls = {"count": 0}

        def fail_first_claim(session, job_id, now):
            calls["count"] += 1
            if calls["count"] == 1:
                raise SQLAlchemyError("synthetic isolated job failure")
            return original_claim(session, job_id, now)

        with patch.object(dispatcher, "_claim", side_effect=fail_first_claim):
            result = dispatcher.run_once()

        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["delivered"], 1)
        self.assertEqual(len(provider.messages), 1)
        self.assertEqual(calls["count"], 2)

    def test_wake_during_delivery_tick_triggers_another_prompt_poll(self) -> None:
        dispatcher = self._dispatcher(RecordingProvider())
        first_tick = threading.Event()
        release_first_tick = threading.Event()
        second_tick = threading.Event()
        calls = {"count": 0}

        def controlled_tick():
            calls["count"] += 1
            if calls["count"] == 1:
                first_tick.set()
                release_first_tick.wait(timeout=2)
            elif calls["count"] == 2:
                second_tick.set()

        with patch.object(dispatcher, "run_once", side_effect=controlled_tick):
            dispatcher.start()
            try:
                self.assertTrue(first_tick.wait(timeout=1))
                # This signal arrives while the first tick is active. It must
                # remain pending and trigger the next tick without poll delay.
                dispatcher.wake()
                release_first_tick.set()
                self.assertTrue(second_tick.wait(timeout=1))
            finally:
                release_first_tick.set()
                dispatcher.stop(timeout=1)

        self.assertGreaterEqual(calls["count"], 2)
        self.assertFalse(dispatcher.is_running)

    def test_concurrent_start_calls_create_only_one_worker(self) -> None:
        dispatcher = self._dispatcher(RecordingProvider())
        caller_count = 6
        barrier = threading.Barrier(caller_count + 1)
        entered = threading.Event()
        release = threading.Event()
        loop_calls = []

        def blocked_loop():
            loop_calls.append(threading.current_thread())
            entered.set()
            release.wait(timeout=2)

        callers = [
            threading.Thread(target=lambda: (barrier.wait(), dispatcher.start()))
            for _ in range(caller_count)
        ]
        try:
            with patch.object(dispatcher, "_loop", side_effect=blocked_loop):
                for caller in callers:
                    caller.start()
                barrier.wait()
                for caller in callers:
                    caller.join(timeout=1)
                self.assertTrue(all(not caller.is_alive() for caller in callers))
                self.assertTrue(entered.wait(timeout=1))
                self.assertEqual(len(loop_calls), 1)
                self.assertIs(dispatcher._thread, loop_calls[0])
        finally:
            release.set()
            dispatcher.stop(timeout=1)

        self.assertFalse(dispatcher.is_running)

    def test_shutdown_timeout_keeps_live_worker_and_prevents_duplicate_start(self) -> None:
        dispatcher = self._dispatcher(RecordingProvider())
        entered = threading.Event()
        release = threading.Event()

        def blocked_tick():
            entered.set()
            release.wait(timeout=2)

        with patch.object(dispatcher, "run_once", side_effect=blocked_tick):
            dispatcher.start()
            dispatcher.wake()
            self.assertTrue(entered.wait(timeout=1))
            original_thread = dispatcher._thread
            try:
                dispatcher.stop(timeout=0.01)
                self.assertTrue(dispatcher.is_running)
                self.assertIs(dispatcher._thread, original_thread)

                # A timed-out stop must not make start() spawn a second worker.
                dispatcher.start()
                self.assertIs(dispatcher._thread, original_thread)
            finally:
                release.set()
                dispatcher.stop(timeout=1)

        self.assertFalse(dispatcher.is_running)
        self.assertIsNone(dispatcher._thread)

    def test_provider_failure_at_retry_ceiling_clears_token_and_stops_retries(self) -> None:
        provider = RecordingProvider(fail_first=True)
        dispatcher = InvitationDeliveryDispatcher(
            session_factory=self.factory,
            provider=provider,
            encryption_key=KEY,
            frontend_base_url="https://employee.example.invalid",
            poll_interval_seconds=60,
            max_attempts=1,
        )

        first = dispatcher.run_once()
        self.assertEqual(first["failed"], 1)
        self.assertEqual(len(provider.messages), 1)
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.status, "failed")
            self.assertEqual(job.attempts, 1)
            self.assertEqual(job.last_error, "RuntimeError")
            self.assertEqual(job.encrypted_token, "")
            self.assertIsNone(job.next_retry_at)
            self.assertIsNone(job.locked_at)

        second = dispatcher.run_once()
        self.assertEqual(second["checked"], 0)
        self.assertEqual(len(provider.messages), 1)

    def test_stale_lease_at_retry_ceiling_is_closed_without_delivery(self) -> None:
        provider = RecordingProvider()
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            job.status = "in_progress"
            job.attempts = 5
            job.locked_at = utcnow() - timedelta(hours=1)
            session.commit()
        result = self._dispatcher(provider).run_once()
        self.assertEqual(result["delivered"], 0)
        self.assertEqual(provider.messages, [])
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.status, "failed")
            self.assertEqual(job.last_error, "attempts_exhausted")
            self.assertEqual(job.encrypted_token, "")

    def test_stale_worker_cannot_overwrite_a_recovered_lease(self) -> None:
        def recover_lease():
            with self.factory() as session:
                job = session.scalar(select(InvitationDeliveryJob))
                job.attempts += 1
                job.locked_at = utcnow() + timedelta(seconds=1)
                session.commit()

        provider = RecordingProvider(on_send=recover_lease)
        dispatcher = self._dispatcher(provider)
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertTrue(dispatcher._claim(session, job.id, utcnow()))
            job_id = job.id

        delivered = dispatcher._deliver(job_id)
        self.assertFalse(delivered)
        with self.factory() as session:
            job = session.get(InvitationDeliveryJob, job_id)
            self.assertEqual(job.status, "in_progress")
            self.assertEqual(job.attempts, 2)
            self.assertNotEqual(job.locked_at, None)

    def test_expired_invitation_is_not_delivered(self) -> None:
        provider = RecordingProvider()
        with self.factory() as session:
            invitation = session.get(Invitation, self.invitation_id)
            invitation.expires_at = utcnow() - timedelta(seconds=1)
            session.commit()

        result = self._dispatcher(provider).run_once()
        self.assertEqual(result["delivered"], 0)
        self.assertEqual(provider.messages, [])
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.last_error, "invitation_inactive")
            self.assertEqual(job.encrypted_token, "")
            self.assertIsNone(job.next_retry_at)
            self.assertIsNone(job.locked_at)

    def test_revoked_invitation_is_not_delivered(self) -> None:
        provider = RecordingProvider()
        with self.factory() as session:
            invitation = session.get(Invitation, self.invitation_id)
            invitation.revoked_at = utcnow()
            session.commit()
        result = self._dispatcher(provider).run_once()
        self.assertEqual(result["delivered"], 0)
        self.assertEqual(provider.messages, [])
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.last_error, "invitation_inactive")
            self.assertEqual(job.encrypted_token, "")


    def test_provider_exception_details_are_not_persisted_or_logged(self) -> None:
        sensitive_marker = "synthetic-recipient-token-secret"

        class LeakyProvider:
            provider_name = "test"

            def send_invitation(self, message):
                raise RuntimeError(f"provider rejected payload: {sensitive_marker}")

        dispatcher = self._dispatcher(LeakyProvider())
        with patch("backend.invitation_delivery_service.logger.warning") as warning:
            result = dispatcher.run_once()

        self.assertEqual(result["failed"], 1)
        warning.assert_called_once()
        logged = " ".join(str(part) for part in warning.call_args.args)
        self.assertNotIn(sensitive_marker, logged)
        with self.factory() as session:
            job = session.scalar(select(InvitationDeliveryJob))
            self.assertEqual(job.status, "failed")
            self.assertEqual(job.last_error, "RuntimeError")
            self.assertNotIn(sensitive_marker, job.last_error)
            self.assertIsNotNone(job.next_retry_at)
            self.assertTrue(job.encrypted_token)


if __name__ == "__main__":
    unittest.main()
