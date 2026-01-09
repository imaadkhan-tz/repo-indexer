"""Added user id for tasks

Revision ID: b8db7fcab05e
Revises: 6ddf597f17b5
Create Date: 2026-01-09 12:50:19.674403

"""
from typing import Sequence, Union
import sqlmodel
from alembic import op
import sqlalchemy as sa

from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = 'b8db7fcab05e'
down_revision: Union[str, Sequence[str], None] = '6ddf597f17b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

schema = settings.database_schema


def upgrade() -> None:
    """Add user_id column to indexing_tasks table."""
    # Add user_id column
    op.add_column(
        'indexing_tasks',
        sa.Column('user_id', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        schema=schema
    )

    # Create index on user_id for faster lookups
    op.create_index(
        f'ix_{schema}_indexing_tasks_user_id',
        'indexing_tasks',
        ['user_id'],
        unique=False,
        schema=schema
    )


def downgrade() -> None:
    """Remove user_id column from indexing_tasks table."""
    # Drop index first
    op.drop_index(
        f'ix_{schema}_indexing_tasks_user_id',
        table_name='indexing_tasks',
        schema=schema
    )

    # Drop column
    op.drop_column('indexing_tasks', 'user_id', schema=schema)
