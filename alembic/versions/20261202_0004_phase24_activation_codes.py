"""Phase 24: Add one-time activation code hash and lockout fields to invitations.

Revision ID: 20261202_0004
Revises: 20261202_0003
Create Date: 2026-12-02 22:28:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261202_0004"
down_revision = "20261202_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invitations", sa.Column("activation_code_hash", sa.String(length=64), nullable=True))
    op.add_column(
        "invitations",
        sa.Column("failed_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("invitations", sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        op.f("ix_invitations_activation_code_hash"),
        "invitations",
        ["activation_code_hash"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_invitations_activation_code_hash"), table_name="invitations")
    op.drop_column("invitations", "locked_at")
    op.drop_column("invitations", "failed_attempts")
    op.drop_column("invitations", "activation_code_hash")
