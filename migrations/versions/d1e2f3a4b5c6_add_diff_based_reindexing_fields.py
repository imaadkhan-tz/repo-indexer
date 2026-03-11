"""Add diff-based reindexing fields

Revision ID: d1e2f3a4b5c6
Revises: c9a1b2d3e4f5
Create Date: 2026-03-05

"""
from typing import Sequence, Union
import sqlmodel
from alembic import op
import sqlalchemy as sa

from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = 'd1e2f3a4b5c6'
down_revision: Union[str, Sequence[str], None] = 'c9a1b2d3e4f5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

schema = settings.database_schema


def upgrade() -> None:
    """Add diff-based re-indexing fields to indexing_tasks and indexing_task_files."""
    # IndexingTask — new fields
    op.add_column(
        'indexing_tasks',
        sa.Column('previous_task_id', sa.Uuid(), nullable=True),
        schema=schema,
    )
    op.add_column(
        'indexing_tasks',
        sa.Column('base_commit', sa.String(length=40), nullable=True),
        schema=schema,
    )
    op.add_column(
        'indexing_tasks',
        sa.Column('is_incremental', sa.Boolean(), nullable=False, server_default='false'),
        schema=schema,
    )
    op.add_column(
        'indexing_tasks',
        sa.Column('incremental_depth', sa.Integer(), nullable=False, server_default='0'),
        schema=schema,
    )
    op.add_column(
        'indexing_tasks',
        sa.Column('force_full_reindex', sa.Boolean(), nullable=False, server_default='false'),
        schema=schema,
    )
    op.add_column(
        'indexing_tasks',
        sa.Column('commit_hash', sa.String(length=40), nullable=True),
        schema=schema,
    )

    # Self-referential FK and index on previous_task_id
    op.create_foreign_key(
        'fk_indexing_tasks_previous_task_id',
        'indexing_tasks',
        'indexing_tasks',
        ['previous_task_id'],
        ['id'],
        source_schema=schema,
        referent_schema=schema,
    )
    op.create_index(
        'ix_indexing_tasks_previous_task_id',
        'indexing_tasks',
        ['previous_task_id'],
        schema=schema,
    )

    # IndexingTaskFile — new field
    op.add_column(
        'indexing_task_files',
        sa.Column('change_status', sa.String(length=20), nullable=True),
        schema=schema,
    )


def downgrade() -> None:
    """Remove diff-based re-indexing fields."""
    op.drop_column('indexing_task_files', 'change_status', schema=schema)
    op.drop_index('ix_indexing_tasks_previous_task_id', table_name='indexing_tasks', schema=schema)
    op.drop_constraint('fk_indexing_tasks_previous_task_id', 'indexing_tasks', schema=schema, type_='foreignkey')
    op.drop_column('indexing_tasks', 'commit_hash', schema=schema)
    op.drop_column('indexing_tasks', 'force_full_reindex', schema=schema)
    op.drop_column('indexing_tasks', 'incremental_depth', schema=schema)
    op.drop_column('indexing_tasks', 'is_incremental', schema=schema)
    op.drop_column('indexing_tasks', 'base_commit', schema=schema)
    op.drop_column('indexing_tasks', 'previous_task_id', schema=schema)
