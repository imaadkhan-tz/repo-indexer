"""Add file dependency tracking for diff indexing

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-03-05

"""
from typing import Sequence, Union
import sqlmodel
from alembic import op
import sqlalchemy as sa

from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = 'e2f3a4b5c6d7'
down_revision: Union[str, Sequence[str], None] = 'd1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

schema = settings.database_schema


def upgrade() -> None:
    """Add file dependency tracking table and impacted_by_dependency field."""
    # New table: indexing_task_file_dependencies
    op.create_table(
        'indexing_task_file_dependencies',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('created_on', sa.DateTime(), nullable=True),
        sa.Column('modified_on', sa.DateTime(), nullable=True),
        sa.Column('task_id', sa.Uuid(), nullable=False),
        sa.Column('source_file_path', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=False),
        sa.Column('target_file_path', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=False),
        sa.ForeignKeyConstraint(
            ['task_id'],
            [f'{schema}.indexing_tasks.id'],
        ),
        sa.PrimaryKeyConstraint('id'),
        schema=schema,
    )
    op.create_index(
        'ix_indexing_task_file_dependencies_task_id',
        'indexing_task_file_dependencies',
        ['task_id'],
        schema=schema,
    )

    # IndexingTaskFile — new field
    op.add_column(
        'indexing_task_files',
        sa.Column('impacted_by_dependency', sa.Boolean(), nullable=False, server_default='false'),
        schema=schema,
    )


def downgrade() -> None:
    """Remove file dependency tracking."""
    op.drop_column('indexing_task_files', 'impacted_by_dependency', schema=schema)
    op.drop_index(
        'ix_indexing_task_file_dependencies_task_id',
        table_name='indexing_task_file_dependencies',
        schema=schema,
    )
    op.drop_table('indexing_task_file_dependencies', schema=schema)
