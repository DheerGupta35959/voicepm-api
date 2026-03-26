"""Add onboarding_completed to users table

Revision ID: 0008_add_onboarding_completed
Revises: 0007_integration_credentials
Create Date: 2026-03-26
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers
revision = "0008_add_onboarding_completed"
down_revision = "0007_integration_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add onboarding_completed column to users table
    op.add_column(
        "users",
        sa.Column(
            "onboarding_completed",
            sa.Boolean(),
            nullable=False,
            server_default="false"
        ),
    )


def downgrade() -> None:
    # Remove onboarding_completed column from users table
    op.drop_column("users", "onboarding_completed")
