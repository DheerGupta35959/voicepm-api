"""add_tenant_id_to_user_stories_and_jira_tasks

Revision ID: e1ec85689257
Revises: 7cbcc8cbb623
Create Date: 2026-03-15 21:01:00.767223
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa




revision = 'e1ec85689257'
down_revision = '7cbcc8cbb623'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add tenant_id column to user_stories table
    op.add_column('user_stories', sa.Column('tenant_id', sa.UUID(as_uuid=True), nullable=True))
    
    # Populate tenant_id from documents table
    op.execute("""
        UPDATE user_stories
        SET tenant_id = (
            SELECT documents.tenant_id
            FROM documents
            WHERE documents.id = user_stories.document_id
        )
    """)
    
    # Make tenant_id NOT NULL
    op.alter_column('user_stories', 'tenant_id', existing_type=sa.UUID(as_uuid=True), nullable=False)
    
    # Create index on tenant_id
    op.create_index(op.f('ix_user_stories_tenant_id'), 'user_stories', ['tenant_id'], unique=False)
    
    # Add foreign key constraint
    op.create_foreign_key(
        'fk_user_stories_tenant_id',
        'user_stories',
        'tenants',
        ['tenant_id'],
        ['id'],
        ondelete='CASCADE'
    )
    
    # Add tenant_id column to jira_tasks table
    op.add_column('jira_tasks', sa.Column('tenant_id', sa.UUID(as_uuid=True), nullable=True))
    
    # Populate tenant_id from documents table
    op.execute("""
        UPDATE jira_tasks
        SET tenant_id = (
            SELECT documents.tenant_id
            FROM documents
            WHERE documents.id = jira_tasks.document_id
        )
    """)
    
    # Make tenant_id NOT NULL
    op.alter_column('jira_tasks', 'tenant_id', existing_type=sa.UUID(as_uuid=True), nullable=False)
    
    # Create index on tenant_id
    op.create_index(op.f('ix_jira_tasks_tenant_id'), 'jira_tasks', ['tenant_id'], unique=False)
    
    # Add foreign key constraint
    op.create_foreign_key(
        'fk_jira_tasks_tenant_id',
        'jira_tasks',
        'tenants',
        ['tenant_id'],
        ['id'],
        ondelete='CASCADE'
    )


def downgrade() -> None:
    # Drop foreign key constraints
    op.drop_constraint('fk_jira_tasks_tenant_id', 'jira_tasks', type_='foreignkey')
    op.drop_constraint('fk_user_stories_tenant_id', 'user_stories', type_='foreignkey')
    
    # Drop indexes
    op.drop_index(op.f('ix_jira_tasks_tenant_id'), table_name='jira_tasks')
    op.drop_index(op.f('ix_user_stories_tenant_id'), table_name='user_stories')
    
    # Drop columns
    op.drop_column('jira_tasks', 'tenant_id')
    op.drop_column('user_stories', 'tenant_id')
