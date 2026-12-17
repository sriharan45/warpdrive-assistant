"""Phase 34: Create control-plane tenant database registry & durable provisioning outbox.

Revision ID: 20261216_0006
Revises: 20261203_0005
Create Date: 2026-12-16 15:00:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261216_0006"
down_revision = "20261203_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "employee_tenant_databases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("neon_project_id", sa.String(length=128), nullable=True),
        sa.Column("neon_branch_id", sa.String(length=128), nullable=True),
        sa.Column("neon_endpoint_id", sa.String(length=128), nullable=True),
        sa.Column(
            "neon_database_name",
            sa.String(length=128),
            server_default=sa.text("'neondb'"),
            nullable=False,
        ),
        sa.Column("neon_role_name", sa.String(length=128), nullable=True),
        sa.Column("encrypted_connection_uri", sa.Text(), nullable=True),
        sa.Column("schema_version", sa.String(length=64), nullable=True),
        sa.Column(
            "provisioning_status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "access_status",
            sa.String(length=32),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("provisioned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "provisioning_status IN ('pending', 'provisioning', 'ready', 'failed', 'suspended')",
            name=op.f("ck_employee_tenant_databases_emp_tenant_db_prov_status_valid"),
        ),
        sa.CheckConstraint(
            "access_status IN ('active', 'suspended')",
            name=op.f("ck_employee_tenant_databases_emp_tenant_db_access_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["users.id"],
            name=op.f("fk_employee_tenant_databases_employee_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_employee_tenant_databases")),
        sa.UniqueConstraint("neon_project_id", name=op.f("uq_employee_tenant_databases_neon_project_id")),
    )
    op.create_index(
        op.f("ix_employee_tenant_databases_employee_id"),
        "employee_tenant_databases",
        ["employee_id"],
        unique=True,
    )
    op.create_index(
        "ix_emp_tenant_db_status_access",
        "employee_tenant_databases",
        ["provisioning_status", "access_status"],
        unique=False,
    )

    op.create_table(
        "tenant_provisioning_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_db_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column(
            "job_type",
            sa.String(length=32),
            server_default=sa.text("'provision'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "job_type IN ('provision', 'migrate', 'reconcile')",
            name=op.f("ck_tenant_provisioning_jobs_tenant_prov_job_type_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'in_progress', 'completed', 'failed')",
            name=op.f("ck_tenant_provisioning_jobs_tenant_prov_job_status_valid"),
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name=op.f("ck_tenant_provisioning_jobs_tenant_prov_job_attempts_non_neg"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["users.id"],
            name=op.f("fk_tenant_provisioning_jobs_employee_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_db_id"],
            ["employee_tenant_databases.id"],
            name=op.f("fk_tenant_provisioning_jobs_tenant_db_id_employee_tenant_databases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_provisioning_jobs")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_tenant_provisioning_jobs_idempotency_key")),
    )
    op.create_index(
        op.f("ix_tenant_provisioning_jobs_employee_id"),
        "tenant_provisioning_jobs",
        ["employee_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tenant_provisioning_jobs_tenant_db_id"),
        "tenant_provisioning_jobs",
        ["tenant_db_id"],
        unique=False,
    )
    op.create_index(
        "ix_tenant_prov_jobs_status_retry",
        "tenant_provisioning_jobs",
        ["status", "next_retry_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_tenant_prov_jobs_status_retry", table_name="tenant_provisioning_jobs")
    op.drop_index(op.f("ix_tenant_provisioning_jobs_tenant_db_id"), table_name="tenant_provisioning_jobs")
    op.drop_index(op.f("ix_tenant_provisioning_jobs_employee_id"), table_name="tenant_provisioning_jobs")
    op.drop_table("tenant_provisioning_jobs")

    op.drop_index("ix_emp_tenant_db_status_access", table_name="employee_tenant_databases")
    op.drop_index(op.f("ix_employee_tenant_databases_employee_id"), table_name="employee_tenant_databases")
    op.drop_table("employee_tenant_databases")
