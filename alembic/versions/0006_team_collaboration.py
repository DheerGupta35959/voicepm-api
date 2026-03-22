"""Add projects, teams, document sharing, and annotations

Revision ID: 0006_team_collaboration
Revises: 0005_document_notes
Create Date: 2026-03-22

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0006_team_collaboration"
down_revision = "0005_document_notes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Create teams table
    op.create_table(
        "teams",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_teams_tenant_name"),
    )
    op.create_index("ix_teams_tenant_id", "teams", ["tenant_id"])

    # 2. Create user_teams junction table
    op.create_table(
        "user_teams",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("team_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "team_id"),
    )

    # 3. Create projects table
    op.create_table(
        "projects",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_projects_tenant_id", "projects", ["tenant_id"])
    op.create_index("ix_projects_owner_id", "projects", ["owner_id"])

    # 4. Add owner_id and visibility to documents
    op.add_column(
        "documents",
        sa.Column("owner_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column("visibility", sa.String(20),
                  nullable=False, server_default="private"),
    )
    op.add_column(
        "documents",
        sa.Column("project_id", sa.UUID(), nullable=True),
    )

    # Create indexes for new document columns
    op.create_index("ix_documents_owner_id", "documents", ["owner_id"])
    op.create_index("ix_documents_project_id", "documents", ["project_id"])

    # 5. Add project_id to conversations
    op.add_column(
        "conversations",
        sa.Column("project_id", sa.UUID(), nullable=True),
    )
    op.create_index("ix_conversations_project_id",
                    "conversations", ["project_id"])

    # 6. Create document_shares table
    op.create_table(
        "document_shares",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("shared_by_user_id", sa.UUID(), nullable=False),
        sa.Column("shared_with_user_id", sa.UUID(), nullable=True),
        sa.Column("team_id", sa.UUID(), nullable=True),
        sa.Column("permission", sa.String(20),
                  nullable=False, server_default="view"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["shared_by_user_id"], [
                                "users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["shared_with_user_id"], [
                                "users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_shares_tenant_id",
                    "document_shares", ["tenant_id"])
    op.create_index("ix_document_shares_document_id",
                    "document_shares", ["document_id"])
    op.create_index("ix_document_shares_shared_with_user_id",
                    "document_shares", ["shared_with_user_id"])
    op.create_index("ix_document_shares_team_id",
                    "document_shares", ["team_id"])

    # 7. Create annotations table
    op.create_table(
        "annotations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("target_type", sa.String(50), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["annotations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_annotations_tenant_id", "annotations", ["tenant_id"])
    op.create_index("ix_annotations_author_id", "annotations", ["author_id"])
    op.create_index("ix_annotations_target", "annotations",
                    ["target_type", "target_id"])
    op.create_index("ix_annotations_parent_id", "annotations", ["parent_id"])

    # 8. Set owner_id for existing documents (from first user in tenant or NULL)
    # This is a placeholder - in production, you might want to set it based on actual ownership
    op.execute("UPDATE documents SET owner_id = NULL, visibility = 'private'")


def downgrade() -> None:
    # Drop annotations
    op.drop_index("ix_annotations_parent_id", table_name="annotations")
    op.drop_index("ix_annotations_target", table_name="annotations")
    op.drop_index("ix_annotations_author_id", table_name="annotations")
    op.drop_index("ix_annotations_tenant_id", table_name="annotations")
    op.drop_table("annotations")

    # Drop document_shares
    op.drop_index("ix_document_shares_team_id", table_name="document_shares")
    op.drop_index("ix_document_shares_shared_with_user_id",
                  table_name="document_shares")
    op.drop_index("ix_document_shares_document_id",
                  table_name="document_shares")
    op.drop_index("ix_document_shares_tenant_id", table_name="document_shares")
    op.drop_table("document_shares")

    # Remove conversation project_id
    op.drop_index("ix_conversations_project_id", table_name="conversations")
    op.drop_column("conversations", "project_id")

    # Remove document columns
    op.drop_index("ix_documents_project_id", table_name="documents")
    op.drop_index("ix_documents_owner_id", table_name="documents")
    op.drop_column("documents", "project_id")
    op.drop_column("documents", "visibility")
    op.drop_column("documents", "owner_id")

    # Drop projects
    op.drop_index("ix_projects_owner_id", table_name="projects")
    op.drop_index("ix_projects_tenant_id", table_name="projects")
    op.drop_table("projects")

    # Drop user_teams
    op.drop_table("user_teams")

    # Drop teams
    op.drop_index("ix_teams_tenant_id", table_name="teams")
    op.drop_table("teams")
