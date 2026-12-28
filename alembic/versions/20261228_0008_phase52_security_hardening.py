"""Phase 52: Add Admin TOTP MFA tables/columns and distributed security rate-limit table.

Revision ID: 20261228_0008
Revises: 20261216_0007
Create Date: 2026-12-28 08:25:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261228_0008"
down_revision = "20261216_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("users", sa.Column("mfa_secret_encrypted", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("mfa_pending_secret_encrypted", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("mfa_enrolled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("mfa_last_totp_step", sa.Integer(), nullable=True))

    op.create_table(
        "admin_mfa_recovery_codes",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_admin_mfa_recovery_codes_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_mfa_recovery_codes")),
        sa.UniqueConstraint("user_id", "code_hash", name="uq_admin_mfa_recovery_user_hash"),
    )
    op.create_index(
        "ix_admin_mfa_recovery_codes_user_id", "admin_mfa_recovery_codes", ["user_id"], unique=False
    )
    op.create_index(
        "ix_admin_mfa_recovery_user_used",
        "admin_mfa_recovery_codes",
        ["user_id", "used_at"],
        unique=False,
    )

    op.create_table(
        "security_rate_limit_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("bucket_key", sa.String(length=256), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_security_rate_limit_events")),
    )
    op.create_index(
        "ix_security_rate_limit_events_bucket_key", "security_rate_limit_events", ["bucket_key"], unique=False
    )
    op.create_index(
        "ix_security_rate_limit_events_expires_at", "security_rate_limit_events", ["expires_at"], unique=False
    )
    op.create_index(
        "ix_rate_limit_bucket_expires",
        "security_rate_limit_events",
        ["bucket_key", "expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_rate_limit_bucket_expires", table_name="security_rate_limit_events")
    op.drop_index("ix_security_rate_limit_events_expires_at", table_name="security_rate_limit_events")
    op.drop_index("ix_security_rate_limit_events_bucket_key", table_name="security_rate_limit_events")
    op.drop_table("security_rate_limit_events")

    op.drop_index("ix_admin_mfa_recovery_user_used", table_name="admin_mfa_recovery_codes")
    op.drop_index("ix_admin_mfa_recovery_codes_user_id", table_name="admin_mfa_recovery_codes")
    op.drop_table("admin_mfa_recovery_codes")

    op.drop_column("users", "mfa_last_totp_step")
    op.drop_column("users", "mfa_enrolled_at")
    op.drop_column("users", "mfa_pending_secret_encrypted")
    op.drop_column("users", "mfa_secret_encrypted")
    op.drop_column("users", "mfa_enabled")
