"""Pydantic v2 request and response schemas for Phase 21 authentication & invitations."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

from backend.security import normalize_email, validate_password_strength


class UserSummary(BaseModel):
    """Publicly safe user profile representation (excludes password_hash and token_version)."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: Literal["admin", "employee"]
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None


class LoginRequest(BaseModel):
    """Email and password login request."""

    model_config = ConfigDict(extra="forbid")

    email: StrictStr = Field(..., min_length=3, max_length=320)
    password: StrictStr = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return normalize_email(value)


class LoginResponse(BaseModel):
    """Authenticated session response (or Step-1 Admin MFA challenge); refresh token uses HttpOnly cookie."""

    model_config = ConfigDict(extra="forbid")

    access_token: str | None = None
    token_type: Literal["bearer"] | None = "bearer"
    expires_in: int = 0
    user: UserSummary | None = None
    tenant_provisioning_status: str | None = None
    mfa_required: bool = False
    mfa_challenge_token: str | None = None


class RefreshRequest(BaseModel):
    """Optional JSON body when browser cookie is not used."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: StrictStr | None = Field(default=None, min_length=16, max_length=512)


class RefreshResponse(BaseModel):
    """Rotated access token response; refresh token is delivered only in an HttpOnly cookie."""

    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class LogoutResponse(BaseModel):
    """Logout revocation response."""

    model_config = ConfigDict(extra="forbid")

    logged_out: bool


class InvitationCreateRequest(BaseModel):
    """Admin-only employee invitation request."""

    model_config = ConfigDict(extra="forbid")

    email: StrictStr = Field(..., min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return normalize_email(value)


class InvitationSummary(BaseModel):
    """Safe invitation record representation (excludes token_hash)."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    email: str
    invited_by: uuid.UUID
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class InvitationCreateResponse(BaseModel):
    """Admin invitation creation response including controlled dev invite URL."""

    model_config = ConfigDict(extra="forbid")

    invitation: InvitationSummary
    invitation_url: str | None = None


class InvitationValidateResponse(BaseModel):
    """Validated invitation metadata prior to employee password creation."""

    model_config = ConfigDict(extra="forbid")

    valid: bool
    email: str
    expires_at: datetime


class InvitationAcceptRequest(BaseModel):
    """Employee invitation acceptance payload setting full name and password."""

    model_config = ConfigDict(extra="forbid")

    token: StrictStr = Field(..., min_length=16, max_length=512)
    full_name: StrictStr = Field(..., min_length=1, max_length=200)
    password: StrictStr = Field(..., min_length=10, max_length=128)

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Full name must not be empty or whitespace-only.")
        return cleaned

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        return validate_password_strength(value)


class InvitationAcceptResponse(BaseModel):
    """Confirmation returned after invited employee activates account."""

    model_config = ConfigDict(extra="forbid")

    activated: bool
    user: UserSummary
    tenant_provisioning_status: str | None = None


class EmployeeCheckEmailRequest(BaseModel):
    """Step-1 employee login check verifying whether email is approved or activated."""

    model_config = ConfigDict(extra="forbid")

    email: StrictStr = Field(..., min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return normalize_email(value)


class EmployeeCheckEmailResponse(BaseModel):
    """Server-verified onboarding state guiding Step-2 employee authentication UI."""

    model_config = ConfigDict(extra="forbid")

    email: str
    status: Literal["activated", "pending_activation", "suspended", "not_approved"]
    expires_at: datetime | None = None


class EmployeeActivateRequest(BaseModel):
    """First-time employee account activation using email + admin-issued activation code."""

    model_config = ConfigDict(extra="forbid")

    email: StrictStr = Field(..., min_length=3, max_length=320)
    activation_code: StrictStr = Field(..., min_length=6, max_length=64)
    full_name: StrictStr = Field(..., min_length=1, max_length=200)
    password: StrictStr = Field(..., min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("activation_code")
    @classmethod
    def _validate_code(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Activation code is required.")
        return cleaned

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Full name must not be empty or whitespace-only.")
        return cleaned

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        return validate_password_strength(value)


EmployeeLifecycleStatusLiteral = Literal[
    "active",
    "suspended",
    "pending_activation",
    "expired",
    "revoked",
    "locked",
]


class AdminEmployeeRecord(BaseModel):
    """Unified Admin employee + pending activation management record."""

    model_config = ConfigDict(extra="forbid")

    id: str
    user_id: uuid.UUID | None = None
    invitation_id: uuid.UUID | None = None
    email: str
    full_name: str | None = None
    status: EmployeeLifecycleStatusLiteral
    is_active: bool
    has_activation_code: bool = False
    expires_at: datetime | None = None
    created_at: datetime
    last_login_at: datetime | None = None


class AdminEmployeeListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdminEmployeeRecord]
    total: int


class AdminEmployeeApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: StrictStr = Field(..., min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return normalize_email(value)


class AdminEmployeeApproveResponse(BaseModel):
    """Returns employee record and newly generated one-time activation code ONCE."""

    model_config = ConfigDict(extra="forbid")

    employee: AdminEmployeeRecord
    activation_code: str
    expires_at: datetime
    notice: str


class MfaVerifyRequest(BaseModel):
    """Step-2 Admin login verification using TOTP or one-time recovery code."""

    model_config = ConfigDict(extra="forbid")

    challenge_token: StrictStr = Field(..., min_length=16, max_length=2048)
    code: StrictStr = Field(..., min_length=4, max_length=32)


class MfaStatusResponse(BaseModel):
    """Admin MFA enrollment state and remaining recovery codes count (never exposes secrets)."""

    model_config = ConfigDict(extra="forbid")

    mfa_enabled: bool
    enrolled_at: datetime | None = None
    recovery_codes_remaining: int


class MfaSetupResponse(BaseModel):
    """One-time Admin TOTP provisioning secret and otpauth URI pending confirmation."""

    model_config = ConfigDict(extra="forbid")

    secret: str
    otpauth_uri: str


class MfaConfirmRequest(BaseModel):
    """Confirm pending Admin TOTP secret using current password and authenticator code."""

    model_config = ConfigDict(extra="forbid")

    current_password: StrictStr = Field(..., min_length=1, max_length=128)
    code: StrictStr = Field(..., min_length=6, max_length=16)


class MfaConfirmResponse(BaseModel):
    """Returns MFA confirmation, newly rotated session token, and single-display recovery codes."""

    model_config = ConfigDict(extra="forbid")

    mfa_enabled: bool
    recovery_codes: list[str]
    session_invalidated: bool
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserSummary


class MfaCredentialActionRequest(BaseModel):
    """Verify current password AND valid TOTP/recovery code before changing MFA settings."""

    model_config = ConfigDict(extra="forbid")

    current_password: StrictStr = Field(..., min_length=1, max_length=128)
    code: StrictStr = Field(..., min_length=4, max_length=32)


class MfaDisableResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mfa_enabled: bool
    session_invalidated: bool
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserSummary


class MfaRecoveryRegenerateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recovery_codes: list[str]
    session_invalidated: bool
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserSummary


class DataDeletionCountsOut(BaseModel):
    """Summary counts for dry-run or permanent employee data deletion across control and tenant DBs."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool
    already_deleted: bool = False
    employee_id: uuid.UUID
    conversations: int = 0
    messages: int = 0
    citations: int = 0
    feedback: int = 0
    permanent_memories: int = 0
    temporary_memories: int = 0
    private_notes: int = 0
    usage_events: int = 0
    refresh_tokens: int = 0
    invitations: int = 0
    tenant_provisioning_jobs: int = 0
    tenant_mappings: int = 0
    neon_project_id: str | None = None
    neon_project_deleted: bool = False


class AdminEmployeeOffboardRequest(BaseModel):
    """Admin permanent offboarding & deletion controls (defaults safely to dry-run preview)."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = True
    delete_neon_project: bool = False
    anonymize_audit_metadata: bool = True
