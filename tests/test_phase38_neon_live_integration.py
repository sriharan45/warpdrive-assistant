"""Live Phase 38 integration test against two isolated Neon sandbox databases.

This test is intentionally opt-in through GitHub Actions secrets. It uses synthetic
employee identities only, writes unique canary rows, and removes those rows in a
finally block. It exercises the production tenant router, URI decryption,
SQLAlchemy PostgreSQL connections, and local-only memory service.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.config import BackendSettings
from backend.database import normalize_database_url
from backend.models import EmployeeTenantDatabase, User
from backend.tenant_crypto import encrypt_tenant_uri
from backend.tenant_migrations import LATEST_TENANT_SCHEMA_VERSION
from backend.tenant_models import TenantPermanentMemory, TenantSchemaMigration, TenantTemporaryMemory
from backend.tenant_router import TenantClientManager


ALICE_URL_ENV = "PHASE38_NEON_ALICE_DATABASE_URL"
BOB_URL_ENV = "PHASE38_NEON_BOB_DATABASE_URL"
KEY_ENV = "PHASE38_NEON_TEST_ENCRYPTION_KEY"


def _count_temporary_rows(factory: sessionmaker[Session]) -> int:
    with factory() as session:
        return int(session.scalar(select(func.count()).select_from(TenantTemporaryMemory)) or 0)


def _assert_latest_schema(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        versions = set(session.scalars(select(TenantSchemaMigration.version)).all())
    assert LATEST_TENANT_SCHEMA_VERSION in versions, (
        f"Tenant schema is missing {LATEST_TENANT_SCHEMA_VERSION}; observed versions: {sorted(versions)}"
    )


def test_phase38_real_neon_two_employee_tenant_memory_integration() -> None:
    """Exercise two live Neon tenant DBs through the application's tenant router."""
    alice_url = os.environ.get(ALICE_URL_ENV, "").strip()
    bob_url = os.environ.get(BOB_URL_ENV, "").strip()
    encryption_key = os.environ.get(KEY_ENV, "").strip()

    if not alice_url or not bob_url or not encryption_key:
        pytest.skip(
            f"Set {ALICE_URL_ENV}, {BOB_URL_ENV}, and {KEY_ENV} in the repository's Actions secrets."
        )
    if len(encryption_key) < 32:
        pytest.fail(f"{KEY_ENV} must be at least 32 characters.")
    if normalize_database_url(alice_url) == normalize_database_url(bob_url):
        pytest.fail("Alice and Bob sandbox connection strings must point to different databases.")

    token = uuid.uuid4().hex
    alice_id = uuid.uuid4()
    bob_id = uuid.uuid4()
    alice_fact = f"Phase38 synthetic Alice integration canary {token}"
    bob_fact = f"Phase38 synthetic Bob integration canary {token}"

    control_engine = create_engine(
        "sqlite://",
        future=True,
        connect_args={"check_same_thread": False},
    )
    User.__table__.create(control_engine)
    EmployeeTenantDatabase.__table__.create(control_engine)
    ControlSession = sessionmaker(
        bind=control_engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    control_session = ControlSession()

    managers: list[TenantClientManager] = []
    temporary_counts: dict[str, int] = {}
    saved_ids: dict[str, str] = {}

    operation_stage = "initializing isolated test tenants"
    try:
        control_session.add_all(
            [
                User(
                    id=alice_id,
                    email=f"phase38-alice-{token}@example.invalid",
                    password_hash="synthetic-test-only",
                    full_name="Phase38 Synthetic Alice",
                    role="employee",
                    is_active=True,
                ),
                User(
                    id=bob_id,
                    email=f"phase38-bob-{token}@example.invalid",
                    password_hash="synthetic-test-only",
                    full_name="Phase38 Synthetic Bob",
                    role="employee",
                    is_active=True,
                ),
            ]
        )
        control_session.flush()
        control_session.add_all(
            [
                EmployeeTenantDatabase(
                    employee_id=alice_id,
                    encrypted_connection_uri=encrypt_tenant_uri(
                        alice_url,
                        encryption_key=encryption_key,
                        employee_id=alice_id,
                    ),
                    schema_version=LATEST_TENANT_SCHEMA_VERSION,
                    provisioning_status="ready",
                    access_status="active",
                ),
                EmployeeTenantDatabase(
                    employee_id=bob_id,
                    encrypted_connection_uri=encrypt_tenant_uri(
                        bob_url,
                        encryption_key=encryption_key,
                        employee_id=bob_id,
                    ),
                    schema_version=LATEST_TENANT_SCHEMA_VERSION,
                    provisioning_status="ready",
                    access_status="active",
                ),
            ]
        )
        control_session.commit()

        settings = BackendSettings(
            memory_enabled=True,
            tenant_secret_encryption_key=encryption_key,
            tenant_pool_max_cached_clients=2,
            tenant_db_pool_size=1,
            tenant_db_max_overflow=1,
            memory_top_k=5,
            memory_min_score=0.0,
        )
        manager = TenantClientManager(settings=settings)
        managers.append(manager)

        operation_stage = "connecting to the first isolated Neon tenant"
        alice_clients = manager.resolve_for_employee(control_session, employee_id=alice_id)
        operation_stage = "connecting to the second isolated Neon tenant"
        bob_clients = manager.resolve_for_employee(control_session, employee_id=bob_id)

        assert alice_clients.uri_fingerprint != bob_clients.uri_fingerprint, (
            "The employee router resolved both synthetic employees to the same database URI."
        )
        assert alice_clients.memory_service is not None
        assert bob_clients.memory_service is not None

        operation_stage = "validating isolated tenant schemas"
        alice_factory = alice_clients.session_factory
        bob_factory = bob_clients.session_factory
        _assert_latest_schema(alice_factory)
        _assert_latest_schema(bob_factory)
        temporary_counts["alice"] = _count_temporary_rows(alice_factory)
        temporary_counts["bob"] = _count_temporary_rows(bob_factory)

        operation_stage = "writing synthetic employee-memory canaries"
        alice_memory = alice_clients.memory_service.add_permanent_memory_explicit(
            employee_id=str(alice_id),
            content=alice_fact,
        )
        bob_memory = bob_clients.memory_service.add_permanent_memory_explicit(
            employee_id=str(bob_id),
            content=bob_fact,
        )
        assert alice_memory is not None
        assert bob_memory is not None
        saved_ids["alice"] = alice_memory.id
        saved_ids["bob"] = bob_memory.id

        operation_stage = "checking employee memory isolation"
        alice_results = alice_clients.memory_service.search_memories(
            employee_id=str(alice_id),
            query=alice_fact,
        )
        bob_results = bob_clients.memory_service.search_memories(
            employee_id=str(bob_id),
            query=bob_fact,
        )
        assert any(item.id == alice_memory.id for item in alice_results)
        assert any(item.id == bob_memory.id for item in bob_results)

        # The opposite employee's memory ID must not resolve inside the other tenant.
        assert bob_clients.memory_service.get_permanent_memory(
            employee_id=str(bob_id),
            memory_id=alice_memory.id,
        ) is None
        assert alice_clients.memory_service.get_permanent_memory(
            employee_id=str(alice_id),
            memory_id=bob_memory.id,
        ) is None
        assert all(item.id != bob_memory.id for item in alice_clients.memory_service.list_permanent_memories(
            employee_id=str(alice_id)
        ))
        assert all(item.id != alice_memory.id for item in bob_clients.memory_service.list_permanent_memories(
            employee_id=str(bob_id)
        ))

        operation_stage = "restarting tenant clients and checking memory durability"
        # Dispose tenant clients and prove the facts are durable after a fresh router instance.
        manager.close_all()
        restarted_manager = TenantClientManager(settings=settings)
        managers.append(restarted_manager)
        restarted_alice = restarted_manager.resolve_for_employee(control_session, employee_id=alice_id)
        restarted_bob = restarted_manager.resolve_for_employee(control_session, employee_id=bob_id)
        assert restarted_alice.memory_service is not None
        assert restarted_bob.memory_service is not None
        assert restarted_alice.memory_service.get_permanent_memory(
            employee_id=str(alice_id),
            memory_id=alice_memory.id,
        ) is not None
        assert restarted_bob.memory_service.get_permanent_memory(
            employee_id=str(bob_id),
            memory_id=bob_memory.id,
        ) is not None

    except Exception as exc:
        pytest.fail(
            f"Live Neon integration failed during {operation_stage} ({type(exc).__name__}); "
            "database connection details are redacted.",
            pytrace=False,
        )
    finally:
        # Close app-managed pools first. The fallback cleanup only targets the random
        # synthetic employee UUIDs created by this invocation.
        for manager_to_close in reversed(managers):
            try:
                manager_to_close.close_all()
            except Exception:
                pass

        for url, employee_id in ((alice_url, alice_id), (bob_url, bob_id)):
            if not url:
                continue
            cleanup_engine = None
            try:
                cleanup_engine = create_engine(
                    normalize_database_url(url),
                    future=True,
                    pool_pre_ping=True,
                    pool_size=1,
                    max_overflow=0,
                    hide_parameters=True,
                )
                with cleanup_engine.begin() as connection:
                    if saved_ids:
                        connection.execute(
                            delete(TenantPermanentMemory).where(
                                TenantPermanentMemory.employee_id == employee_id,
                                TenantPermanentMemory.id.in_(
                                    [uuid.UUID(value) for value in saved_ids.values()]
                                ),
                            )
                        )
            except Exception:
                # Never emit a database driver's connection parameters into public Actions logs.
                pass
            finally:
                if cleanup_engine is not None:
                    cleanup_engine.dispose()

        control_session.close()
        control_engine.dispose()

    # This final assertion runs after cleanup by querying the two tenants independently.
    for label, url in (("alice", alice_url), ("bob", bob_url)):
        if not url:
            continue
        verify_engine = None
        try:
            verify_engine = create_engine(
                normalize_database_url(url),
                future=True,
                pool_pre_ping=True,
                hide_parameters=True,
            )
            verify_factory = sessionmaker(bind=verify_engine, class_=Session, expire_on_commit=False)
            with verify_factory() as verify_session:
                residual = int(
                    verify_session.scalar(
                        select(func.count()).select_from(TenantPermanentMemory).where(
                            TenantPermanentMemory.id.in_(
                                [uuid.UUID(value) for value in saved_ids.values()]
                            )
                        )
                    )
                    or 0
                )
                assert residual == 0, "Synthetic Phase 38 canary rows were not fully cleaned up."
            expected_temporary_rows = temporary_counts[label]
            actual_temporary_rows = _count_temporary_rows(verify_factory)
            assert actual_temporary_rows == expected_temporary_rows, (
                f"{label} sandbox temporary-memory rows changed during the integration test."
            )
        except Exception as exc:
            pytest.fail(
                f"Neon sandbox post-cleanup verification failed for tenant {label} "
                f"({type(exc).__name__}); database connection details are redacted.",
                pytrace=False,
            )
        finally:
            if verify_engine is not None:
                verify_engine.dispose()
