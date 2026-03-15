from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0002_document_processing_status"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("status", sa.String(length=20), nullable=True))
    op.add_column("documents", sa.Column("progress", sa.Integer(), nullable=True))
    op.add_column("documents", sa.Column("error_message", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_documents_status", "documents", ["status"])

    op.execute("UPDATE documents SET updated_at = created_at WHERE updated_at IS NULL")
    op.execute(
        """
        UPDATE documents d
        SET
            status = CASE
                WHEN EXISTS (
                    SELECT 1
                    FROM document_chunks c
                    WHERE c.document_id = d.id AND c.tenant_id = d.tenant_id
                ) THEN 'completed'
                ELSE 'pending'
            END,
            progress = CASE
                WHEN EXISTS (
                    SELECT 1
                    FROM document_chunks c
                    WHERE c.document_id = d.id AND c.tenant_id = d.tenant_id
                ) THEN 100
                ELSE 0
            END
        WHERE d.status IS NULL OR d.progress IS NULL
        """
    )

    op.alter_column(
        "documents",
        "status",
        existing_type=sa.String(length=20),
        nullable=False,
        server_default="pending",
    )
    op.alter_column(
        "documents",
        "progress",
        existing_type=sa.Integer(),
        nullable=False,
        server_default="0",
    )
    op.alter_column(
        "documents",
        "updated_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def downgrade() -> None:
    op.drop_index("ix_documents_status", table_name="documents")
    op.drop_column("documents", "updated_at")
    op.drop_column("documents", "error_message")
    op.drop_column("documents", "progress")
    op.drop_column("documents", "status")
