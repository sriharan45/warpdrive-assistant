"""Phase 34: Decouple usage_events from central conversations/messages FKs and add aggregate rating.

Revision ID: 20261216_0007
Revises: 20261216_0006
Create Date: 2026-12-16 15:30:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261216_0007"
down_revision = "20261216_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    with op.batch_alter_table("usage_events", recreate="always" if is_sqlite else "auto") as batch_op:
        batch_op.drop_constraint(op.f("fk_usage_events_conversation_id_conversations"), type_="foreignkey")
        batch_op.drop_constraint(op.f("fk_usage_events_message_id_messages"), type_="foreignkey")
        batch_op.add_column(sa.Column("feedback_rating", sa.String(length=16), nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_usage_events_usage_event_feedback_rating_valid"),
            "feedback_rating IS NULL OR feedback_rating IN ('helpful', 'unhelpful')",
        )

    op.create_index("ix_usage_events_emp_msg", "usage_events", ["employee_id", "message_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_usage_events_emp_msg", table_name="usage_events")

    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    # Safely NULL only tenant-only conversation/message UUIDs that have no corresponding
    # central row so restoring central FKs succeeds while preserving valid central references.
    bind.execute(
        sa.text(
            "UPDATE usage_events SET conversation_id = NULL "
            "WHERE conversation_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.id = usage_events.conversation_id)"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE usage_events SET message_id = NULL "
            "WHERE message_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.id = usage_events.message_id)"
        )
    )

    with op.batch_alter_table("usage_events", recreate="always" if is_sqlite else "auto") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_usage_events_usage_event_feedback_rating_valid"),
            type_="check",
        )
        batch_op.drop_column("feedback_rating")
        batch_op.create_foreign_key(
            op.f("fk_usage_events_conversation_id_conversations"),
            "conversations",
            ["conversation_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            op.f("fk_usage_events_message_id_messages"),
            "messages",
            ["message_id"],
            ["id"],
            ondelete="SET NULL",
        )
