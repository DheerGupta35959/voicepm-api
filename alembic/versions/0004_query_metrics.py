"""Add query_metrics table for tracking query performance

Revision ID: 0004_query_metrics
Revises: 0003_structured_outputs
Create Date: 2026-03-19

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0004_query_metrics"
down_revision = "0003_structured_outputs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "query_metrics",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("response_time_ms", sa.Integer(), nullable=False),
        sa.Column("user_feedback", sa.String(length=20), nullable=True),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("answer_length", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_query_metrics_conversation_id",
                    "query_metrics", ["conversation_id"])
    op.create_index("ix_query_metrics_document_id",
                    "query_metrics", ["document_id"])
    op.create_index("ix_query_metrics_created_at",
                    "query_metrics", ["created_at"])
    op.create_index("ix_query_metrics_tenant_id",
                    "query_metrics", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_query_metrics_tenant_id", table_name="query_metrics")
    op.drop_index("ix_query_metrics_created_at", table_name="query_metrics")
    op.drop_index("ix_query_metrics_document_id", table_name="query_metrics")
    op.drop_index("ix_query_metrics_conversation_id",
                  table_name="query_metrics")
    op.drop_table("query_metrics")
