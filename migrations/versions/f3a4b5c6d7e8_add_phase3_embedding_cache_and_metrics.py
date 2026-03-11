"""Add Phase 3: embedding cache table and incremental metrics

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-03-05

"""
from typing import Sequence, Union
import sqlmodel
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = 'f3a4b5c6d7e8'
down_revision: Union[str, Sequence[str], None] = 'e2f3a4b5c6d7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

schema = settings.database_schema


def upgrade() -> None:
    """Add embedding_cache table and incremental_metrics field."""
    # Create embedding_cache table
    op.create_table(
        'embedding_cache',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('created_on', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('modified_on', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('content_hash', sa.String(length=64), nullable=False, index=True),
        sa.Column('model_name', sa.String(length=100), nullable=False),
        sa.Column('dim', sa.Integer(), nullable=False),
        sa.Column('embedding', JSONB(), nullable=False),
        sa.Column('hit_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_accessed_at', sa.DateTime(), nullable=True),
        schema=schema,
    )
    op.create_index(
        'idx_embedding_cache_lookup',
        'embedding_cache',
        ['content_hash', 'model_name'],
        unique=True,
        schema=schema,
    )

    # Add incremental_metrics JSONB field to indexing_tasks
    op.add_column(
        'indexing_tasks',
        sa.Column('incremental_metrics', JSONB(), nullable=True),
        schema=schema,
    )


def downgrade() -> None:
    """Remove embedding_cache table and incremental_metrics field."""
    op.drop_column('indexing_tasks', 'incremental_metrics', schema=schema)
    op.drop_index('idx_embedding_cache_lookup', table_name='embedding_cache', schema=schema)
    op.drop_table('embedding_cache', schema=schema)
