"""Secure one-time initial administrator bootstrap command (Phase 21)."""

from __future__ import annotations

import getpass
import os
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import load_backend_settings
from backend.database import create_db_engine, create_session_factory, session_scope
from backend.models import AuditLog, User
from backend.security import hash_password, normalize_email, sanitize_audit_metadata


class BootstrapDeniedError(RuntimeError):
    """Raised when bootstrap is attempted after an admin account already exists."""


def bootstrap_initial_admin(
    session: Session,
    email: str,
    full_name: str,
    password: str,
) -> User:
    """Create the initial active Admin user strictly once when zero admins exist."""
    normalized = normalize_email(email)
    cleaned_name = full_name.strip() if isinstance(full_name, str) else ""
    if not cleaned_name or len(cleaned_name) > 200:
        raise ValueError("Administrator full_name must be between 1 and 200 characters.")

    existing_admin_count = session.scalar(
        select(func.count()).select_from(User).where(User.role == "admin")
    ) or 0
    if existing_admin_count > 0:
        session.add(
            AuditLog(
                actor_user_id=None,
                action="admin.bootstrap_rejected",
                target_type="user",
                target_id=normalized,
                metadata_json=sanitize_audit_metadata({"reason": "admin_already_exists"}),
            )
        )
        session.flush()
        raise BootstrapDeniedError("Initial administrator account already exists; bootstrap denied.")

    existing_email_user = session.scalar(select(User).where(User.email == normalized))
    if existing_email_user is not None:
        raise ValueError(f"A user with email {normalized!r} already exists.")

    password_hash = hash_password(password, enforce_policy=True)
    admin = User(
        email=normalized,
        password_hash=password_hash,
        full_name=cleaned_name,
        role="admin",
        is_active=True,
        token_version=1,
    )
    session.add(admin)
    session.flush()

    session.add(
        AuditLog(
            actor_user_id=admin.id,
            action="admin.bootstrapped",
            target_type="user",
            target_id=str(admin.id),
            metadata_json=sanitize_audit_metadata({"email": admin.email, "role": "admin"}),
        )
    )
    session.flush()
    return admin


def main() -> int:
    """Interactive/env-based one-time bootstrap CLI (`python -m backend.bootstrap_admin`)."""
    settings = load_backend_settings()
    if not settings.database_url:
        print("Error: DATABASE_URL must be configured before running admin bootstrap.", file=sys.stderr)
        return 1

    email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL") or input("Initial Admin Email: ").strip()
    full_name = os.environ.get("BOOTSTRAP_ADMIN_FULL_NAME") or input("Initial Admin Full Name: ").strip()
    password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD") or getpass.getpass("Initial Admin Password: ")

    engine = create_db_engine(settings.database_url)
    factory = create_session_factory(engine)
    try:
        with session_scope(factory) as session:
            admin = bootstrap_initial_admin(
                session=session,
                email=email,
                full_name=full_name,
                password=password,
            )
            print(f"Bootstrapped initial admin user id={admin.id} email={admin.email}.")
        return 0
    except (BootstrapDeniedError, ValueError) as exc:
        print(f"Bootstrap refused: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
