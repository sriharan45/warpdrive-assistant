"""Phase 26B: Create isolated document_blobs table for PostgreSQL BYTEA / SQLite LargeBinary storage.

Revision ID: 20261203_0005
Revises: 20261202_0004
Create Date: 2026-12-03 10:42:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261203_0005"
down_revision = "20261202_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    blob_type = sa.LargeBinary().with_variant(postgresql.BYTEA(), "postgresql")

    op.create_table(
        "document_blobs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("document_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("content_bytes", blob_type, nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("file_size > 0", name=op.f("ck_document_blobs_document_blob_file_size_positive")),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], name=op.f("fk_document_blobs_document_id_documents"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_blobs")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_document_blobs_storage_key")),
    )
    op.create_index(op.f("ix_document_blobs_storage_key"), "document_blobs", ["storage_key"], unique=False)
    op.create_index(op.f("ix_document_blobs_document_id"), "document_blobs", ["document_id"], unique=False)
    op.create_index(op.f("ix_document_blobs_checksum_sha256"), "document_blobs", ["checksum_sha256"], unique=False)
    op.create_index(
        "uq_document_blobs_document_id",
        "document_blobs",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("document_id IS NOT NULL"),
        sqlite_where=sa.text("document_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_document_blobs_document_id", table_name="document_blobs")
    op.drop_index(op.f("ix_document_blobs_checksum_sha256"), table_name="document_blobs")
    op.drop_index(op.f("ix_document_blobs_document_id"), table_name="document_blobs")
    op.drop_index(op.f("ix_document_blobs_storage_key"), table_name="document_blobs")
    op.drop_table("document_blobs")
