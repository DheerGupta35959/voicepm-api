"""add_tenant_id_to_risks

Revision ID: 7cbcc8cbb623
Revises: 0003
Create Date: 2026-03-15 20:58:08.538788
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa




revision = '7cbcc8cbb623'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add tenant_id column to risks table with a temporary default
    op.add_column('risks', sa.Column('tenant_id', sa.UUID(as_uuid=True), nullable=True))
    
    # Get the tenant_id from the documents table through document_id relationship
    # This assumes all risks are associated with documents that already have tenant_id
    op.execute("""
        UPDATE risks
        SET tenant_id = (
            SELECT documents.tenant_id
            FROM documents
            WHERE documents.id = risks.document_id
        )
    """)
    
    # Now make the column NOT NULL
    op.alter_column('risks', 'tenant_id', existing_type=sa.UUID(as_uuid=True), nullable=False)
    
    # Create index on tenant_id
    op.create_index(op.f('ix_risks_tenant_id'), 'risks', ['tenant_id'], unique=False)
    
    # Add foreign key constraint
    op.create_foreign_key(
        'fk_risks_tenant_id',
        'risks',
        'tenants',
        ['tenant_id'],
        ['id'],
        ondelete='CASCADE'
    )


def downgrade() -> None:
    # Drop foreign key constraint
    op.drop_constraint('fk_risks_tenant_id', 'risks', type_='foreignkey')
    
    # Drop index
    op.drop_index(op.f('ix_risks_tenant_id'), table_name='risks')
    
    # Drop column
    op.drop_column('risks', 'tenant_id')
