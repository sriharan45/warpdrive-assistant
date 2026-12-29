"""Phase 90: durable encrypted invitation delivery outbox.

Revision ID: 20261229_0009
Revises: 20261228_0008
Create Date: 2026-12-29 12:45:00+00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261229_0009"
down_revision = "20261228_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invitation_delivery_jobs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("invitation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("recipient_email", sa.String(length=320), nullable=False),
        sa.Column("invited_by_email", sa.String(length=320), nullable=False),
        sa.Column("encrypted_token", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["invitation_id"], ["invitations.id"],
            name=op.f("fk_invitation_delivery_jobs_invitation_id_invitations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invitation_delivery_jobs")),
        sa.UniqueConstraint("invitation_id", name="uq_invitation_delivery_invitation"),
        sa.CheckConstraint(
            "status IN ('pending', 'in_progress', 'delivered', 'failed')",
            name=op.f("ck_invitation_delivery_jobs_invitation_delivery_status_valid"),
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name=op.f("ck_invitation_delivery_jobs_invitation_delivery_attempts_non_neg"),
        ),
    )
    op.create_index(
        "ix_invitation_delivery_status_retry",
        "invitation_delivery_jobs",
        ["status", "next_retry_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_invitation_delivery_status_retry", table_name="invitation_delivery_jobs")
    op.drop_table("invitation_delivery_jobs")
