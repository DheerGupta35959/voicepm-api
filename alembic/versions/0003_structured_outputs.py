"""create structured outputs tables

Revision ID: 0003
Revises: 0002_document_processing_status
Create Date: 2026-03-15

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '0003'
down_revision = '0002_document_processing_status'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create enums for priority and severity
    priority_enum = sa.Enum('HIGH', 'MEDIUM', 'LOW', name='priorityenum')
    severity_enum = sa.Enum('HIGH', 'MEDIUM', 'LOW', name='severityenum')
    
    # Create user_stories table
    op.create_table(
        'user_stories',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('role', sa.Text(), nullable=False),
        sa.Column('feature', sa.Text(), nullable=False),
        sa.Column('benefit', sa.Text(), nullable=False),
        sa.Column('acceptance_criteria', sa.Text(), nullable=True),
        sa.Column('priority', priority_enum, nullable=False, default='MEDIUM'),
        sa.Column('is_edited', sa.Integer(), nullable=False, default=0),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_user_stories_document_id'), 'user_stories', ['document_id'], unique=False)
    
    # Create jira_tasks table
    op.create_table(
        'jira_tasks',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('acceptance_criteria', sa.Text(), nullable=True),
        sa.Column('estimated_effort', sa.Text(), nullable=True),
        sa.Column('is_edited', sa.Integer(), nullable=False, default=0),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_jira_tasks_document_id'), 'jira_tasks', ['document_id'], unique=False)
    
    # Create risks table
    op.create_table(
        'risks',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('severity', severity_enum, nullable=False, default='MEDIUM'),
        sa.Column('category', sa.Text(), nullable=False, default='General'),
        sa.Column('mitigation', sa.Text(), nullable=False),
        sa.Column('is_edited', sa.Integer(), nullable=False, default=0),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_risks_document_id'), 'risks', ['document_id'], unique=False)


def downgrade() -> None:
    # Drop tables in reverse order
    op.drop_index(op.f('ix_risks_document_id'), table_name='risks')
    op.drop_table('risks')
    
    op.drop_index(op.f('ix_jira_tasks_document_id'), table_name='jira_tasks')
    op.drop_table('jira_tasks')
    
    op.drop_index(op.f('ix_user_stories_document_id'), table_name='user_stories')
    op.drop_table('user_stories')
    
    # Drop enums
    op.execute('DROP TYPE IF EXISTS priorityenum')
    op.execute('DROP TYPE IF EXISTS severityenum')
