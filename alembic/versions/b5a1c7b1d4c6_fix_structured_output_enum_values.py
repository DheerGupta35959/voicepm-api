"""fix structured output enum values

Revision ID: b5a1c7b1d4c6
Revises: e1ec85689257
Create Date: 2026-03-15 00:00:00.000000
"""

from __future__ import annotations

from alembic import op


revision = "b5a1c7b1d4c6"
down_revision = "e1ec85689257"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TYPE priorityenum_new AS ENUM ('High', 'Medium', 'Low')")
    op.execute("ALTER TABLE user_stories ALTER COLUMN priority DROP DEFAULT")
    op.execute(
        "ALTER TABLE user_stories ALTER COLUMN priority "
        "TYPE priorityenum_new USING (INITCAP(priority::text))::priorityenum_new"
    )
    op.execute("ALTER TABLE user_stories ALTER COLUMN priority SET DEFAULT 'Medium'")
    op.execute("DROP TYPE priorityenum")
    op.execute("ALTER TYPE priorityenum_new RENAME TO priorityenum")

    op.execute("CREATE TYPE severityenum_new AS ENUM ('High', 'Medium', 'Low')")
    op.execute("ALTER TABLE risks ALTER COLUMN severity DROP DEFAULT")
    op.execute(
        "ALTER TABLE risks ALTER COLUMN severity "
        "TYPE severityenum_new USING (INITCAP(severity::text))::severityenum_new"
    )
    op.execute("ALTER TABLE risks ALTER COLUMN severity SET DEFAULT 'Medium'")
    op.execute("DROP TYPE severityenum")
    op.execute("ALTER TYPE severityenum_new RENAME TO severityenum")


def downgrade() -> None:
    op.execute("CREATE TYPE priorityenum_old AS ENUM ('HIGH', 'MEDIUM', 'LOW')")
    op.execute("ALTER TABLE user_stories ALTER COLUMN priority DROP DEFAULT")
    op.execute(
        "ALTER TABLE user_stories ALTER COLUMN priority "
        "TYPE priorityenum_old USING (UPPER(priority::text))::priorityenum_old"
    )
    op.execute("ALTER TABLE user_stories ALTER COLUMN priority SET DEFAULT 'MEDIUM'")
    op.execute("DROP TYPE priorityenum")
    op.execute("ALTER TYPE priorityenum_old RENAME TO priorityenum")

    op.execute("CREATE TYPE severityenum_old AS ENUM ('HIGH', 'MEDIUM', 'LOW')")
    op.execute("ALTER TABLE risks ALTER COLUMN severity DROP DEFAULT")
    op.execute(
        "ALTER TABLE risks ALTER COLUMN severity "
        "TYPE severityenum_old USING (UPPER(severity::text))::severityenum_old"
    )
    op.execute("ALTER TABLE risks ALTER COLUMN severity SET DEFAULT 'MEDIUM'")
    op.execute("DROP TYPE severityenum")
    op.execute("ALTER TYPE severityenum_old RENAME TO severityenum")

