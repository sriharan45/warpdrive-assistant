"""Break-glass console command to reset an Admin's TOTP MFA enrollment (operator CLI only)."""

from __future__ import annotations

import os
import sys

from sqlalchemy import delete, select

from backend.config import load_backend_settings
from backend.database import create_db_engine, create_session_factory, session_scope
from backend.models import AdminMfaRecoveryCode, AuditLog, RefreshToken, User, utcnow
from backend.security import normalize_email, sanitize_audit_metadata


def reset_admin_mfa_by_email(session, *, email: str) -> bool:
    """Clear MFA secrets and invalidate all active sessions for one Admin user via CLI recovery."""
    normalized = normalize_email(email)
    user = session.scalar(select(User).where(User.email == normalized, User.role == "admin"))
    if user is None:
        return False

    now = utcnow()
    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    user.mfa_pending_secret_encrypted = None
    user.mfa_enrolled_at = None
    user.mfa_last_totp_step = None
    user.token_version = int(user.token_version) + 1
    user.updated_at = now

    session.execute(delete(AdminMfaRecoveryCode).where(AdminMfaRecoveryCode.user_id == user.id))
    session.execute(
        RefreshToken.__table__.update()
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    session.add(
        AuditLog(
            actor_user_id=None,
            action="admin.mfa_cli_recovery_reset",
            target_type="user",
            target_id=str(user.id),
            metadata_json=sanitize_audit_metadata({"email": user.email, "session_invalidated": True}),
        )
    )
    return True


def main() -> int:
    settings = load_backend_settings()
    if not settings.database_url:
        print("Error: DATABASE_URL must be configured.", file=sys.stderr)
        return 1
    raw_email = os.environ.get("RESET_ADMIN_MFA_EMAIL") or input("Admin email to reset MFA: ").strip()
    confirm = os.environ.get("RESET_ADMIN_MFA_CONFIRM") or input("Type RESET_MFA to confirm: ").strip()
    if confirm != "RESET_MFA":
        print("Aborted: confirmation did not match.", file=sys.stderr)
        return 1

    engine = create_db_engine(settings.database_url)
    factory = create_session_factory(engine)
    try:
        with session_scope(factory) as session:
            ok = reset_admin_mfa_by_email(session, email=raw_email)
            if not ok:
                print("No matching admin user found.", file=sys.stderr)
                return 1
        print("Admin MFA reset and all active sessions revoked.")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
