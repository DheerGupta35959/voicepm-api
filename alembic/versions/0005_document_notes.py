"""Add document_notes table for document annotations

Revision ID: 0005_document_notes
Revises: 0004_query_metrics
Create Date: 2026-03-21

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0005_document_notes"
down_revision = "0004_query_metrics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_notes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("page_reference", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_notes_tenant_id",
                    "document_notes", ["tenant_id"])
    op.create_index("ix_document_notes_document_id",
                    "document_notes", ["document_id"])
    op.create_index("ix_document_notes_created_at",
                    "document_notes", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_document_notes_created_at", table_name="document_notes")
    op.drop_index("ix_document_notes_document_id", table_name="document_notes")
    op.drop_index("ix_document_notes_tenant_id", table_name="document_notes")
    op.drop_table("document_notes")
