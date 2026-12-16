"""Phase 34: Create employee_temporary_memories table with indexes and PostgreSQL RLS.

Revision ID: 20261216_0006
Revises: 20261203_0005
Create Date: 2026-12-16 07:10:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261216_0006"
down_revision = "20261203_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

    op.create_table(
        "employee_temporary_memories",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("employee_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("memory_content", sa.Text(), nullable=False),
        sa.Column("memory_type", sa.String(length=32), server_default=sa.text("'task'"), nullable=False),
        sa.Column("source_conversation_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), server_default=sa.text("'active'"), nullable=False),
        sa.Column("metadata", json_type, server_default=sa.text("'{}'"), nullable=False),
        sa.CheckConstraint(
            "memory_type IN ('task', 'plan', 'work_progress', 'event')",
            name=op.f("ck_employee_temporary_memories_emp_temp_mem_type_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'completed', 'cancelled')",
            name=op.f("ck_employee_temporary_memories_emp_temp_mem_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["users.id"],
            name=op.f("fk_employee_temporary_memories_employee_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_conversation_id"],
            ["conversations.id"],
            name=op.f("fk_employee_temporary_memories_source_conversation_id_conversations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_employee_temporary_memories")),
    )
    op.create_index(
        op.f("ix_employee_temporary_memories_employee_id"),
        "employee_temporary_memories",
        ["employee_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_employee_temporary_memories_source_conversation_id"),
        "employee_temporary_memories",
        ["source_conversation_id"],
        unique=False,
    )
    op.create_index(
        "ix_emp_temp_mem_emp_status_expires",
        "employee_temporary_memories",
        ["employee_id", "status", "expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_emp_temp_mem_emp_created",
        "employee_temporary_memories",
        ["employee_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_emp_temp_mem_expires_at",
        "employee_temporary_memories",
        ["expires_at"],
        unique=False,
    )

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE employee_temporary_memories ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE employee_temporary_memories FORCE ROW LEVEL SECURITY")
        op.execute(
            """
            CREATE POLICY employee_temporary_memories_isolation ON employee_temporary_memories
                USING (
                    current_setting('app.rls_mode', true) IN ('cleanup', 'admin')
                    OR employee_id::text = NULLIF(current_setting('app.current_employee_id', true), '')
                )
                WITH CHECK (
                    current_setting('app.rls_mode', true) IN ('cleanup', 'admin')
                    OR employee_id::text = NULLIF(current_setting('app.current_employee_id', true), '')
                )
            """
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS employee_temporary_memories_isolation ON employee_temporary_memories")
        op.execute("ALTER TABLE employee_temporary_memories NO FORCE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE employee_temporary_memories DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_emp_temp_mem_expires_at", table_name="employee_temporary_memories")
    op.drop_index("ix_emp_temp_mem_emp_created", table_name="employee_temporary_memories")
    op.drop_index("ix_emp_temp_mem_emp_status_expires", table_name="employee_temporary_memories")
    op.drop_index(
        op.f("ix_employee_temporary_memories_source_conversation_id"),
        table_name="employee_temporary_memories",
    )
    op.drop_index(
        op.f("ix_employee_temporary_memories_employee_id"),
        table_name="employee_temporary_memories",
    )
    op.drop_table("employee_temporary_memories")
