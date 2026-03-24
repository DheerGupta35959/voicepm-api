"""Create integration_credentials table

Revision ID: 0007_integration_credentials
Revises: 0006_team_collaboration
Create Date: 2026-03-24
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers
revision = "0007_integration_credentials"
down_revision = "0006_team_collaboration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create integration_credentials table
    op.create_table(
        "integration_credentials",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        # jira, notion, slack
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("credentials_encrypted", sa.Text(), nullable=False),
        sa.Column("settings", postgresql.JSONB(),
                  nullable=False, server_default="{}"),
        sa.Column("is_active", sa.Boolean(),
                  nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "user_id", "provider", name="uix_integration_credential"
        ),
    )

    # Create indexes
    op.create_index(
        "ix_integration_credentials_tenant_id",
        "integration_credentials",
        ["tenant_id"],
    )
    op.create_index(
        "ix_integration_credentials_user_id",
        "integration_credentials",
        ["user_id"],
    )
    op.create_index(
        "ix_integration_credentials_provider",
        "integration_credentials",
        ["provider"],
    )


def downgrade() -> None:
    # Drop indexes
    op.drop_index(
        "ix_integration_credentials_provider", table_name="integration_credentials"
    )
    op.drop_index(
        "ix_integration_credentials_user_id", table_name="integration_credentials"
    )
    op.drop_index(
        "ix_integration_credentials_tenant_id", table_name="integration_credentials"
    )

    # Drop table
    op.drop_table("integration_credentials")
