"""Authentication and invitation onboarding routes for WarpDrive Assistant (Phase 21)."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.auth_dependencies import get_current_user, require_admin
from backend.auth_schemas import (
    EmployeeActivateRequest,
    EmployeeCheckEmailRequest,
    EmployeeCheckEmailResponse,
    InvitationAcceptRequest,
    InvitationAcceptResponse,
    InvitationCreateRequest,
    InvitationCreateResponse,
    InvitationSummary,
    InvitationValidateResponse,
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    MfaConfirmRequest,
    MfaConfirmResponse,
    MfaCredentialActionRequest,
    MfaDisableResponse,
    MfaRecoveryRegenerateResponse,
    MfaSetupResponse,
    MfaStatusResponse,
    MfaVerifyRequest,
    RefreshRequest,
    RefreshResponse,
    UserSummary,
)
from backend.config import BackendSettings
from backend.database import get_db_session
from backend.email_service import InvitationDeliveryProvider
from backend.mfa import (
    build_otpauth_uri,
    create_mfa_challenge_token,
    decode_mfa_challenge_token,
    decrypt_mfa_secret,
    encrypt_mfa_secret,
    generate_recovery_codes,
    generate_totp_secret,
    hash_recovery_code,
    resolve_mfa_encryption_material,
    verify_totp_code,
)
from backend.models import AdminMfaRecoveryCode, AuditLog, Invitation, InvitationDeliveryJob, RefreshToken, User, utcnow
from backend.tenant_provisioning_service import TenantProvisioningService
from backend.tenant_crypto import encrypt_invitation_token
from backend.security import (
    LoginRateLimiter,
    SlidingWindowRateLimiter,
    constant_time_equals,
    create_access_token,
    ensure_utc,
    extract_client_ip,
    generate_secure_token,
    hash_activation_code,
    hash_password,
    hash_token,
    sanitize_audit_metadata,
    verify_password,
)


REFRESH_COOKIE_NAME = "warpdrive_refresh_token"
REFRESH_COOKIE_PATH = "/api/auth"

auth_router = APIRouter(prefix="/api/auth", tags=["authentication"])


def _client_ip(request: Request) -> str:
    remote_host = str(request.client.host) if (request.client and request.client.host) else None
    settings: BackendSettings | None = getattr(request.app.state, "settings", None)
    trusted = settings.trusted_proxy_ips if settings is not None else ()
    return extract_client_ip(
        remote_host=remote_host,
        x_forwarded_for=request.headers.get("x-forwarded-for"),
        trusted_proxy_cidrs=trusted,
    )


def _validate_refresh_logout_csrf(
    request: Request,
    settings: BackendSettings,
    *,
    using_cookie: bool,
) -> None:
    """Validate Origin/Referer against allowed CORS origins and require custom header on cross-site/HTTPS cookie calls."""
    allowed = set(settings.allowed_origins)
    req_with = (request.headers.get("x-requested-with") or "").strip().lower()
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()

    raw_origin = request.headers.get("origin")
    raw_referer = request.headers.get("referer")
    if raw_origin is not None:
        cleaned_origin = raw_origin.strip().rstrip("/")
        if cleaned_origin not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin cookie request rejected by CSRF policy.",
            )
    elif raw_referer is not None:
        parsed = urlsplit(raw_referer.strip())
        referer_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/") if parsed.scheme and parsed.netloc else ""
        if referer_origin not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin cookie request rejected by CSRF policy.",
            )
    elif using_cookie and (sec_fetch_site or settings.cookie_secure):
        if req_with not in {"warpdrive", "xmlhttprequest"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing trusted Origin or CSRF confirmation header.",
            )

    if using_cookie and sec_fetch_site == "cross-site" and req_with not in {"warpdrive", "xmlhttprequest"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-site cookie request requires X-Requested-With confirmation header.",
        )


def _set_refresh_cookie(response: Response, raw_token: str, settings: BackendSettings) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        max_age=settings.refresh_token_expire_days * 86_400,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="none" if settings.cookie_secure else "lax",
    )


def _clear_refresh_cookie(response: Response, settings: BackendSettings) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="none" if settings.cookie_secure else "lax",
    )


def _require_jwt_secret(request: Request) -> str:
    settings: BackendSettings = request.app.state.settings
    if not settings.jwt_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is not configured.",
        )
    return settings.jwt_secret


def _record_audit(
    session: Session,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    session.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata_json=sanitize_audit_metadata(metadata),
        )
    )


def _commit_auth_transaction(session: Session) -> None:
    """Commit authentication state or fail closed with a sanitized service error."""
    try:
        session.commit()
    except SQLAlchemyError:
        try:
            session.rollback()
        except SQLAlchemyError:
            pass
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily unavailable. Please retry shortly.",
        ) from None


def _find_valid_invitation_by_raw_token(session: Session, raw_token: str) -> Invitation | None:
    try:
        token_hash = hash_token(raw_token)
    except ValueError:
        return None
    inv = session.scalar(select(Invitation).where(Invitation.token_hash == token_hash))
    if inv is None:
        return None
    if inv.revoked_at is not None or inv.accepted_at is not None:
        return None
    if ensure_utc(inv.expires_at) <= utcnow():
        return None
    return inv


@auth_router.post("/login", response_model=LoginResponse)
def login(
    request: Request,
    response: Response,
    body: LoginRequest,
    session: Session = Depends(get_db_session),
) -> LoginResponse:
    """Authenticate an active user with Argon2id verification, rate limiting, and token issuance."""
    settings: BackendSettings = request.app.state.settings
    jwt_secret = _require_jwt_secret(request)
    limiter: LoginRateLimiter = request.app.state.login_rate_limiter

    ip = _client_ip(request)
    rate_key = f"{ip}|{body.email}"
    if limiter.is_blocked(rate_key):
        _record_audit(
            session,
            action="auth.login_rate_limited",
            target_type="user",
            target_id=body.email,
            metadata={"ip": ip},
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please wait before retrying.",
        )

    user = session.scalar(select(User).where(User.email == body.email))
    password_ok = user is not None and verify_password(body.password, user.password_hash)

    if user is None or not password_ok or not user.is_active:
        limiter.record_failure(rate_key)
        reason = "inactive_account" if (user is not None and password_ok and not user.is_active) else "bad_credentials"
        _record_audit(
            session,
            action="auth.login_failed",
            actor_user_id=user.id if user is not None else None,
            target_type="user",
            target_id=body.email,
            metadata={"reason": reason, "ip": ip},
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    limiter.reset(rate_key)
    now = utcnow()
    if user.role == "admin" and user.mfa_enabled:
        challenge_token = create_mfa_challenge_token(
            user_id=user.id,
            token_version=user.token_version,
            jwt_secret=jwt_secret,
            expires_seconds=300,
        )
        _record_audit(
            session,
            action="auth.mfa_challenge_issued",
            actor_user_id=user.id,
            target_type="user",
            target_id=str(user.id),
            metadata={"role": user.role, "ip": ip},
        )
        session.commit()
        return LoginResponse(
            access_token=None,
            token_type=None,
            expires_in=0,
            user=None,
            mfa_required=True,
            mfa_challenge_token=challenge_token,
        )

    user.last_login_at = now

    raw_refresh, refresh_hash = generate_secure_token(32)
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=refresh_hash,
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
    )
    session.add(refresh_row)
    session.flush()

    access_token, expires_in = create_access_token(
        user_id=user.id,
        role=user.role,
        token_version=user.token_version,
        jwt_secret=jwt_secret,
        expires_minutes=settings.access_token_expire_minutes,
    )
    _record_audit(
        session,
        action="auth.login_success",
        actor_user_id=user.id,
        target_type="user",
        target_id=str(user.id),
        metadata={"role": user.role, "ip": ip},
    )
    session.commit()

    _set_refresh_cookie(response, raw_refresh, settings)
    return LoginResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserSummary.model_validate(user),
    )


def _mfa_key_material(request: Request) -> str:
    settings: BackendSettings = request.app.state.settings
    try:
        return resolve_mfa_encryption_material(
            tenant_secret_encryption_key=settings.tenant_secret_encryption_key,
            jwt_secret=settings.jwt_secret,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin MFA encryption key material is not configured.",
        ) from exc


def _verify_admin_second_factor(
    session: Session,
    *,
    user: User,
    code: str,
    key_material: str,
    allow_recovery_code: bool = True,
) -> tuple[bool, str | None]:
    """Verify TOTP code or one-time recovery code, consuming replay state cleanly."""
    if not user.mfa_secret_encrypted:
        return False, None
    try:
        secret = decrypt_mfa_secret(
            user.mfa_secret_encrypted,
            key_material=key_material,
            user_id=user.id,
        )
    except ValueError:
        return False, None

    totp_ok, matched_step = verify_totp_code(
        secret,
        code,
        last_used_step=user.mfa_last_totp_step,
    )
    if totp_ok and matched_step is not None:
        user.mfa_last_totp_step = matched_step
        return True, "totp"

    if allow_recovery_code:
        try:
            presented_hash = hash_recovery_code(user.id, code)
        except ValueError:
            return False, None
        candidates = session.scalars(
            select(AdminMfaRecoveryCode).where(
                AdminMfaRecoveryCode.user_id == user.id,
                AdminMfaRecoveryCode.used_at.is_(None),
            )
        ).all()
        for row in candidates:
            if constant_time_equals(row.code_hash, presented_hash):
                row.used_at = utcnow()
                return True, "recovery_code"

    return False, None


def _replace_recovery_codes(session: Session, user_id: uuid.UUID) -> list[str]:
    existing_rows = session.scalars(
        select(AdminMfaRecoveryCode).where(AdminMfaRecoveryCode.user_id == user_id)
    ).all()
    for row in existing_rows:
        session.delete(row)
    session.flush()

    plain_codes = generate_recovery_codes(8)
    for raw_code in plain_codes:
        session.add(
            AdminMfaRecoveryCode(
                user_id=user_id,
                code_hash=hash_recovery_code(user_id, raw_code),
            )
        )
    session.flush()
    return plain_codes


def _invalidate_prior_and_rotate_session(
    request: Request,
    session: Session,
    user: User,
) -> tuple[str, int, str]:
    """Revoke all prior JWT/refresh sessions via token_version bump and issue a rotated session."""
    settings: BackendSettings = request.app.state.settings
    jwt_secret = _require_jwt_secret(request)
    now = utcnow()

    user.token_version = int(user.token_version) + 1
    user.updated_at = now
    session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    raw_refresh, refresh_hash = generate_secure_token(32)
    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        )
    )
    access_token, expires_in = create_access_token(
        user_id=user.id,
        role=user.role,
        token_version=user.token_version,
        jwt_secret=jwt_secret,
        expires_minutes=settings.access_token_expire_minutes,
    )
    return access_token, expires_in, raw_refresh


@auth_router.post("/mfa/verify", response_model=LoginResponse)
def verify_mfa_login(
    request: Request,
    response: Response,
    body: MfaVerifyRequest,
    session: Session = Depends(get_db_session),
) -> LoginResponse:
    """Complete Step-2 Admin TOTP or one-time recovery code login verification."""
    settings: BackendSettings = request.app.state.settings
    jwt_secret = _require_jwt_secret(request)
    key_material = _mfa_key_material(request)
    limiter: LoginRateLimiter = request.app.state.login_rate_limiter
    ip = _client_ip(request)

    try:
        claims = decode_mfa_challenge_token(body.challenge_token, jwt_secret=jwt_secret)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired MFA verification session. Please sign in again.",
        ) from exc

    user_id = uuid.UUID(str(claims["sub"]))
    rate_key = f"mfa_verify|{ip}|{user_id}"
    if limiter.is_blocked(rate_key):
        _record_audit(
            session,
            action="auth.mfa_rate_limited",
            actor_user_id=user_id,
            target_type="user",
            target_id=str(user_id),
            metadata={"ip": ip},
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed MFA attempts. Please wait before retrying.",
        )

    user = session.scalar(select(User).where(User.id == user_id))
    if (
        user is None
        or not user.is_active
        or user.role != "admin"
        or not user.mfa_enabled
        or int(user.token_version) != int(claims["ver"])
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired MFA verification session.",
        )

    ok, method_used = _verify_admin_second_factor(
        session,
        user=user,
        code=body.code,
        key_material=key_material,
        allow_recovery_code=True,
    )
    if not ok:
        limiter.record_failure(rate_key)
        _record_audit(
            session,
            action="auth.mfa_failed",
            actor_user_id=user.id,
            target_type="user",
            target_id=str(user.id),
            metadata={"ip": ip},
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticator or recovery code.",
        )

    limiter.reset(rate_key)
    now = utcnow()
    user.last_login_at = now

    raw_refresh, refresh_hash = generate_secure_token(32)
    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        )
    )
    access_token, expires_in = create_access_token(
        user_id=user.id,
        role=user.role,
        token_version=user.token_version,
        jwt_secret=jwt_secret,
        expires_minutes=settings.access_token_expire_minutes,
    )
    _record_audit(
        session,
        action="auth.mfa_login_success",
        actor_user_id=user.id,
        target_type="user",
        target_id=str(user.id),
        metadata={"method": method_used, "ip": ip},
    )
    session.commit()

    _set_refresh_cookie(response, raw_refresh, settings)
    return LoginResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserSummary.model_validate(user),
    )


@auth_router.get("/admin/mfa/status", response_model=MfaStatusResponse)
def get_admin_mfa_status(
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> MfaStatusResponse:
    remaining = int(
        session.query(AdminMfaRecoveryCode)
        .filter(
            AdminMfaRecoveryCode.user_id == admin_user.id,
            AdminMfaRecoveryCode.used_at.is_(None),
        )
        .count()
    )
    return MfaStatusResponse(
        mfa_enabled=bool(admin_user.mfa_enabled),
        enrolled_at=admin_user.mfa_enrolled_at,
        recovery_codes_remaining=remaining,
    )


@auth_router.post("/admin/mfa/setup", response_model=MfaSetupResponse)
def setup_admin_mfa(
    request: Request,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> MfaSetupResponse:
    """Generate a pending encrypted TOTP secret for interactive Admin authenticator enrollment."""
    key_material = _mfa_key_material(request)
    raw_secret = generate_totp_secret()
    admin_user.mfa_pending_secret_encrypted = encrypt_mfa_secret(
        raw_secret,
        key_material=key_material,
        user_id=admin_user.id,
    )
    _record_audit(
        session,
        action="admin.mfa_setup_started",
        actor_user_id=admin_user.id,
        target_type="user",
        target_id=str(admin_user.id),
    )
    _commit_auth_transaction(session)
    return MfaSetupResponse(
        secret=raw_secret,
        otpauth_uri=build_otpauth_uri(raw_secret, account_email=admin_user.email),
    )


@auth_router.post("/admin/mfa/confirm", response_model=MfaConfirmResponse)
def confirm_admin_mfa(
    request: Request,
    response: Response,
    body: MfaConfirmRequest,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> MfaConfirmResponse:
    """Verify current password + pending TOTP code, activate MFA, generate recovery codes, and rotate sessions."""
    if not verify_password(body.current_password, admin_user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid current password.")
    if not admin_user.mfa_pending_secret_encrypted:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No pending MFA setup found.")

    key_material = _mfa_key_material(request)
    pending_secret = decrypt_mfa_secret(
        admin_user.mfa_pending_secret_encrypted,
        key_material=key_material,
        user_id=admin_user.id,
    )
    ok, matched_step = verify_totp_code(pending_secret, body.code)
    if not ok or matched_step is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid authenticator verification code.")

    now = utcnow()
    admin_user.mfa_secret_encrypted = encrypt_mfa_secret(
        pending_secret,
        key_material=key_material,
        user_id=admin_user.id,
    )
    admin_user.mfa_pending_secret_encrypted = None
    admin_user.mfa_enabled = True
    admin_user.mfa_enrolled_at = now
    admin_user.mfa_last_totp_step = matched_step
    recovery_codes = _replace_recovery_codes(session, admin_user.id)
    access_token, expires_in, raw_refresh = _invalidate_prior_and_rotate_session(request, session, admin_user)
    _record_audit(
        session,
        action="admin.mfa_enabled",
        actor_user_id=admin_user.id,
        target_type="user",
        target_id=str(admin_user.id),
        metadata={"session_invalidated": True},
    )
    _commit_auth_transaction(session)
    _set_refresh_cookie(response, raw_refresh, request.app.state.settings)

    return MfaConfirmResponse(
        mfa_enabled=True,
        recovery_codes=recovery_codes,
        session_invalidated=True,
        access_token=access_token,
        expires_in=expires_in,
        user=UserSummary.model_validate(admin_user),
    )


@auth_router.post("/admin/mfa/recovery-codes/regenerate", response_model=MfaRecoveryRegenerateResponse)
def regenerate_admin_recovery_codes(
    request: Request,
    response: Response,
    body: MfaCredentialActionRequest,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> MfaRecoveryRegenerateResponse:
    """Regenerate single-use Admin MFA recovery codes cleanly after password + TOTP verification."""
    if not admin_user.mfa_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Admin MFA is not enabled.")
    if not verify_password(body.current_password, admin_user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid current password.")

    key_material = _mfa_key_material(request)
    ok, _ = _verify_admin_second_factor(
        session,
        user=admin_user,
        code=body.code,
        key_material=key_material,
        allow_recovery_code=False,
    )
    if not ok:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authenticator code.")

    recovery_codes = _replace_recovery_codes(session, admin_user.id)
    access_token, expires_in, raw_refresh = _invalidate_prior_and_rotate_session(request, session, admin_user)
    _record_audit(
        session,
        action="admin.mfa_recovery_regenerated",
        actor_user_id=admin_user.id,
        target_type="user",
        target_id=str(admin_user.id),
        metadata={"session_invalidated": True},
    )
    _commit_auth_transaction(session)
    _set_refresh_cookie(response, raw_refresh, request.app.state.settings)

    return MfaRecoveryRegenerateResponse(
        recovery_codes=recovery_codes,
        session_invalidated=True,
        access_token=access_token,
        expires_in=expires_in,
        user=UserSummary.model_validate(admin_user),
    )


@auth_router.post("/admin/mfa/disable", response_model=MfaDisableResponse)
def disable_admin_mfa(
    request: Request,
    response: Response,
    body: MfaCredentialActionRequest,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> MfaDisableResponse:
    """Disable Admin MFA only after verifying BOTH current password and valid TOTP/recovery code."""
    if not admin_user.mfa_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Admin MFA is already disabled.")
    if not verify_password(body.current_password, admin_user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid current password.")

    key_material = _mfa_key_material(request)
    ok, method_used = _verify_admin_second_factor(
        session,
        user=admin_user,
        code=body.code,
        key_material=key_material,
        allow_recovery_code=True,
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticator or recovery code.",
        )

    admin_user.mfa_enabled = False
    admin_user.mfa_secret_encrypted = None
    admin_user.mfa_pending_secret_encrypted = None
    admin_user.mfa_enrolled_at = None
    admin_user.mfa_last_totp_step = None
    existing_codes = session.scalars(
        select(AdminMfaRecoveryCode).where(AdminMfaRecoveryCode.user_id == admin_user.id)
    ).all()
    for row in existing_codes:
        session.delete(row)

    access_token, expires_in, raw_refresh = _invalidate_prior_and_rotate_session(request, session, admin_user)
    _record_audit(
        session,
        action="admin.mfa_disabled",
        actor_user_id=admin_user.id,
        target_type="user",
        target_id=str(admin_user.id),
        metadata={"method": method_used, "session_invalidated": True},
    )
    _commit_auth_transaction(session)
    _set_refresh_cookie(response, raw_refresh, request.app.state.settings)

    return MfaDisableResponse(
        mfa_enabled=False,
        session_invalidated=True,
        access_token=access_token,
        expires_in=expires_in,
        user=UserSummary.model_validate(admin_user),
    )


def _load_refresh_token_for_update(session: Session, token_hash: str) -> RefreshToken | None:
    """Lock a refresh-token row so concurrent rotations serialize on PostgreSQL."""
    return session.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )


@auth_router.post("/refresh", response_model=RefreshResponse)
def refresh_tokens(
    request: Request,
    response: Response,
    body: RefreshRequest | None = None,
    session: Session = Depends(get_db_session),
) -> RefreshResponse:
    """Rotate a valid refresh token; reuse of a previously rotated token revokes the user's tokens."""
    settings: BackendSettings = request.app.state.settings
    jwt_secret = _require_jwt_secret(request)

    body_token = body.refresh_token if body and body.refresh_token else None
    cookie_token = request.cookies.get(REFRESH_COOKIE_NAME)
    _validate_refresh_logout_csrf(
        request,
        settings,
        using_cookie=bool(cookie_token and not body_token),
    )

    raw_token = body_token or cookie_token
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token.")

    try:
        token_hash = hash_token(raw_token)
        existing = _load_refresh_token_for_update(session, token_hash)
        if existing is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token.")

        now = utcnow()
        if existing.revoked_at is not None or existing.replaced_by_token_id is not None:
            # Refresh-token reuse detected: revoke all active sessions for this user immediately.
            session.execute(
                update(RefreshToken)
                .where(RefreshToken.user_id == existing.user_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            _record_audit(
                session,
                action="auth.refresh_reuse_detected",
                actor_user_id=existing.user_id,
                target_type="refresh_token",
                target_id=str(existing.id),
                metadata={"revoked_all_active_tokens": True},
            )
            session.commit()
            _clear_refresh_cookie(response, settings)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token.")

        if ensure_utc(existing.expires_at) <= now:
            existing.revoked_at = now
            _record_audit(
                session,
                action="auth.refresh_expired",
                actor_user_id=existing.user_id,
                target_type="refresh_token",
                target_id=str(existing.id),
            )
            session.commit()
            _clear_refresh_cookie(response, settings)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token.")

        user = session.scalar(select(User).where(User.id == existing.user_id))
        if user is None or not user.is_active:
            existing.revoked_at = now
            session.commit()
            _clear_refresh_cookie(response, settings)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token.")

        new_raw, new_hash = generate_secure_token(32)
        new_row = RefreshToken(
            user_id=user.id,
            token_hash=new_hash,
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        )
        session.add(new_row)
        session.flush()

        existing.revoked_at = now
        existing.replaced_by_token_id = new_row.id

        access_token, expires_in = create_access_token(
            user_id=user.id,
            role=user.role,
            token_version=user.token_version,
            jwt_secret=jwt_secret,
            expires_minutes=settings.access_token_expire_minutes,
        )
        _record_audit(
            session,
            action="auth.refresh_rotated",
            actor_user_id=user.id,
            target_type="refresh_token",
            target_id=str(new_row.id),
        )
        session.commit()
    except SQLAlchemyError:
        # A failed lookup/flush/commit must not issue a replacement cookie or leave
        # the old token revoked while its replacement is uncommitted.
        try:
            session.rollback()
        except SQLAlchemyError:
            # Preserve the sanitized service-unavailable response if cleanup also fails.
            pass
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily unavailable. Please retry shortly.",
        ) from None

    _set_refresh_cookie(response, new_raw, settings)
    return RefreshResponse(
        access_token=access_token,
        expires_in=expires_in,
    )


@auth_router.post("/logout", response_model=LogoutResponse)
def logout(
    request: Request,
    response: Response,
    body: RefreshRequest | None = None,
    session: Session = Depends(get_db_session),
) -> LogoutResponse:
    """Revoke the presented refresh token and clear browser refresh cookie."""
    settings: BackendSettings = request.app.state.settings
    body_token = body.refresh_token if body and body.refresh_token else None
    cookie_token = request.cookies.get(REFRESH_COOKIE_NAME)
    _validate_refresh_logout_csrf(
        request,
        settings,
        using_cookie=bool(cookie_token and not body_token),
    )
    raw_token = body_token or cookie_token

    try:
        if raw_token:
            token_hash = hash_token(raw_token)
            existing = session.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
            if existing is not None and existing.revoked_at is None:
                existing.revoked_at = utcnow()
                _record_audit(
                    session,
                    action="auth.logout",
                    actor_user_id=existing.user_id,
                    target_type="refresh_token",
                    target_id=str(existing.id),
                )
                session.commit()
    except SQLAlchemyError:
        try:
            session.rollback()
        except SQLAlchemyError:
            # Keep logout's database outage response sanitized even if cleanup fails.
            pass
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily unavailable. Please retry shortly.",
        ) from None

    _clear_refresh_cookie(response, settings)
    return LogoutResponse(logged_out=True)


@auth_router.get("/me", response_model=UserSummary)
def get_me(current_user: User = Depends(get_current_user)) -> UserSummary:
    """Return authenticated active user's profile."""
    return UserSummary.model_validate(current_user)


@auth_router.post(
    "/invitations",
    response_model=InvitationCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    request: Request,
    body: InvitationCreateRequest,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> InvitationCreateResponse:
    """Admin-only endpoint creating a single-use employee invitation with SHA-256 hashed token."""
    settings: BackendSettings = request.app.state.settings
    delivery: InvitationDeliveryProvider = request.app.state.invitation_delivery

    existing_user = session.scalar(select(User).where(User.email == body.email))
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to create invitation for this email.",
        )

    now = utcnow()
    existing_pending = session.scalar(
        select(Invitation).where(
            Invitation.email == body.email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
    )
    if existing_pending is not None:
        if ensure_utc(existing_pending.expires_at) > now:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An active pending invitation already exists for this email.",
            )
        # Auto-revoke stale expired invitation so admin can issue a fresh one cleanly.
        existing_pending.revoked_at = now
        session.flush()

    raw_token, token_hash = generate_secure_token(32)
    expires_at = now + timedelta(hours=settings.invitation_token_expire_hours)

    invitation = Invitation(
        email=body.email,
        token_hash=token_hash,
        invited_by=admin_user.id,
        expires_at=expires_at,
    )
    session.add(invitation)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active pending invitation already exists for this email.",
        ) from exc

    key_material = settings.tenant_secret_encryption_key or settings.jwt_secret
    try:
        encrypted_token = encrypt_invitation_token(
            raw_token,
            key_material=key_material,
            invitation_id=invitation.id,
        )
    except (ValueError, RuntimeError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Invitation service is temporarily unavailable. Please retry shortly.",
        ) from None

    session.add(
        InvitationDeliveryJob(
            invitation_id=invitation.id,
            recipient_email=invitation.email,
            invited_by_email=admin_user.email,
            encrypted_token=encrypted_token,
            status="pending",
            attempts=0,
        )
    )
    _record_audit(
        session,
        action="invitation.created",
        actor_user_id=admin_user.id,
        target_type="invitation",
        target_id=str(invitation.id),
        metadata={"recipient_email": invitation.email, "delivery_provider": delivery.provider_name},
    )
    _commit_auth_transaction(session)

    dispatcher = getattr(request.app.state, "invitation_delivery_dispatcher", None)
    if dispatcher is not None:
        dispatcher.wake()

    development_url = (
        f"{settings.frontend_base_url.rstrip('/')}/invite?token={raw_token}"
        if delivery.provider_name == "development" and getattr(delivery, "expose_url", False)
        else None
    )
    return InvitationCreateResponse(
        invitation=InvitationSummary.model_validate(invitation),
        invitation_url=development_url,
    )


@auth_router.post("/invitations/{invitation_id}/revoke", response_model=InvitationSummary)
def revoke_invitation(
    invitation_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> InvitationSummary:
    """Admin-only endpoint revoking a pending employee invitation."""
    inv = session.scalar(select(Invitation).where(Invitation.id == invitation_id))
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found.")
    if inv.accepted_at is not None or inv.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invitation is no longer pending.",
        )

    inv.revoked_at = utcnow()
    _record_audit(
        session,
        action="invitation.revoked",
        actor_user_id=admin_user.id,
        target_type="invitation",
        target_id=str(inv.id),
        metadata={"recipient_email": inv.email},
    )
    _commit_auth_transaction(session)
    return InvitationSummary.model_validate(inv)


@auth_router.get("/invitations/validate", response_model=InvitationValidateResponse)
def validate_invitation(
    token: str = Query(..., min_length=16, max_length=512),
    session: Session = Depends(get_db_session),
) -> InvitationValidateResponse:
    """Validate an invitation token before rendering the password setup UI."""
    inv = _find_valid_invitation_by_raw_token(session, token)
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation is invalid or has expired.",
        )

    existing_user = session.scalar(select(User).where(User.email == inv.email))
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation is invalid or has expired.",
        )

    return InvitationValidateResponse(
        valid=True,
        email=inv.email,
        expires_at=ensure_utc(inv.expires_at),
    )


def _enqueue_provisioning_if_enabled(
    request: Request | None,
    session: Session,
    employee_id: uuid.UUID,
) -> str | None:
    """Persist durable outbox job for async tenant provisioning and return accurate state."""
    settings: BackendSettings | None = getattr(request.app.state, "settings", None) if request is not None else None
    if settings is not None and not getattr(settings, "tenant_auto_provision_on_activation", True):
        return None
    prov_svc: TenantProvisioningService | None = (
        getattr(request.app.state, "tenant_provisioning_service", None) if request is not None else None
    )
    if prov_svc is None:
        return None
    tenant, _job = prov_svc.enqueue_for_employee(session, employee_id=employee_id)
    return tenant.provisioning_status


def _wake_provisioning_dispatcher(request: Request | None) -> None:
    """Signal background dispatcher asynchronously after committing outbox entry (non-blocking)."""
    if request is None:
        return
    dispatcher = getattr(request.app.state, "tenant_provisioning_dispatcher", None)
    if dispatcher is not None and hasattr(dispatcher, "wake"):
        dispatcher.wake()


@auth_router.post("/invitations/accept", response_model=InvitationAcceptResponse)
def accept_invitation(
    request: Request,
    body: InvitationAcceptRequest,
    session: Session = Depends(get_db_session),
) -> InvitationAcceptResponse:
    """Activate an invited employee account once and mark the invitation accepted."""
    inv = _find_valid_invitation_by_raw_token(session, body.token)
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation is invalid or has expired.",
        )

    existing_user = session.scalar(select(User).where(User.email == inv.email))
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invitation cannot be activated for this email.",
        )

    employee = User(
        email=inv.email,
        password_hash=hash_password(body.password, enforce_policy=True),
        full_name=body.full_name,
        role="employee",
        is_active=True,
        token_version=1,
    )
    session.add(employee)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invitation cannot be activated for this email.",
        ) from exc

    inv.accepted_at = utcnow()
    prov_status = _enqueue_provisioning_if_enabled(request, session, employee.id)
    _record_audit(
        session,
        action="invitation.accepted",
        actor_user_id=employee.id,
        target_type="invitation",
        target_id=str(inv.id),
        metadata={"email": employee.email, "role": employee.role},
    )
    _commit_auth_transaction(session)
    _wake_provisioning_dispatcher(request)

    return InvitationAcceptResponse(
        activated=True,
        user=UserSummary.model_validate(employee),
        tenant_provisioning_status=prov_status,
    )


MAX_ACTIVATION_FAILED_ATTEMPTS = 5


@auth_router.post("/employee/check-email", response_model=EmployeeCheckEmailResponse)
def employee_check_email(
    request: Request,
    body: EmployeeCheckEmailRequest,
    session: Session = Depends(get_db_session),
) -> EmployeeCheckEmailResponse:
    """Verify whether an email is approved, pending activation, or already active."""
    ip = _client_ip(request)
    check_limiter: SlidingWindowRateLimiter | None = getattr(request.app.state, "employee_check_rate_limiter", None)
    if check_limiter is not None:
        allowed, retry_after = check_limiter.allow_request(f"emp_check:{ip}")
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many email verification checks. Please wait before trying again.",
                headers={"Retry-After": str(retry_after)},
            )

    user = session.scalar(select(User).where(User.email == body.email))
    if user is not None:
        if user.role != "employee":
            return EmployeeCheckEmailResponse(email=body.email, status="not_approved")
        return EmployeeCheckEmailResponse(
            email=body.email,
            status="activated" if user.is_active else "suspended",
        )

    now = utcnow()
    inv = session.scalar(
        select(Invitation)
        .where(
            Invitation.email == body.email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .order_by(Invitation.created_at.desc())
    )
    if (
        inv is not None
        and inv.activation_code_hash is not None
        and inv.locked_at is None
        and inv.failed_attempts < MAX_ACTIVATION_FAILED_ATTEMPTS
        and ensure_utc(inv.expires_at) > now
    ):
        return EmployeeCheckEmailResponse(
            email=body.email,
            status="pending_activation",
            expires_at=ensure_utc(inv.expires_at),
        )

    return EmployeeCheckEmailResponse(email=body.email, status="not_approved")


@auth_router.post("/employee/activate", response_model=LoginResponse)
def employee_activate(
    request: Request,
    response: Response,
    body: EmployeeActivateRequest,
    session: Session = Depends(get_db_session),
) -> LoginResponse:
    """Activate an approved employee account using email + one-time activation code and establish session."""
    settings: BackendSettings = request.app.state.settings
    jwt_secret = _require_jwt_secret(request)
    limiter: LoginRateLimiter = request.app.state.login_rate_limiter
    ip = _client_ip(request)
    rate_key = f"activate|{ip}|{body.email}"

    if limiter.is_blocked(rate_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invalid activation attempts. Please wait before retrying.",
        )

    existing_user = session.scalar(select(User).where(User.email == body.email))
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account is already registered. Sign in with your password.",
        )

    inv = session.scalar(
        select(Invitation)
        .where(
            Invitation.email == body.email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .order_by(Invitation.created_at.desc())
    )
    now = utcnow()
    if inv is None or inv.activation_code_hash is None:
        limiter.record_failure(rate_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid activation code or email address.",
        )

    if inv.locked_at is not None or inv.failed_attempts >= MAX_ACTIVATION_FAILED_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="This activation code has been locked due to too many failed attempts. Request a new code from an administrator.",
        )

    if ensure_utc(inv.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Activation code has expired. Request a new code from an administrator.",
        )

    try:
        presented_hash = hash_activation_code(body.email, body.activation_code)
    except ValueError as exc:
        limiter.record_failure(rate_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid activation code format.",
        ) from exc

    if not constant_time_equals(inv.activation_code_hash, presented_hash):
        limiter.record_failure(rate_key)
        inv.failed_attempts = int(inv.failed_attempts) + 1
        if inv.failed_attempts >= MAX_ACTIVATION_FAILED_ATTEMPTS:
            inv.locked_at = now
        _record_audit(
            session,
            action="employee.activation_failed",
            target_type="invitation",
            target_id=str(inv.id),
            metadata={"email": body.email, "failed_attempts": inv.failed_attempts, "ip": ip},
        )
        session.commit()
        if inv.locked_at is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="This activation code has been locked due to too many failed attempts. Request a new code from an administrator.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid activation code or email address.",
        )

    limiter.reset(rate_key)
    employee = User(
        email=inv.email,
        password_hash=hash_password(body.password, enforce_policy=True),
        full_name=body.full_name,
        role="employee",
        is_active=True,
        token_version=1,
        last_login_at=now,
    )
    session.add(employee)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to activate account for this email.",
        ) from exc

    inv.accepted_at = now
    raw_refresh, refresh_hash = generate_secure_token(32)
    session.add(
        RefreshToken(
            user_id=employee.id,
            token_hash=refresh_hash,
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        )
    )
    access_token, expires_in = create_access_token(
        user_id=employee.id,
        role=employee.role,
        token_version=employee.token_version,
        jwt_secret=jwt_secret,
        expires_minutes=settings.access_token_expire_minutes,
    )
    prov_status = _enqueue_provisioning_if_enabled(request, session, employee.id)
    _record_audit(
        session,
        action="employee.activated",
        actor_user_id=employee.id,
        target_type="user",
        target_id=str(employee.id),
        metadata={"email": employee.email, "invitation_id": str(inv.id), "ip": ip},
    )
    session.commit()
    _wake_provisioning_dispatcher(request)

    _set_refresh_cookie(response, raw_refresh, settings)
    return LoginResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserSummary.model_validate(employee),
        tenant_provisioning_status=prov_status,
    )
