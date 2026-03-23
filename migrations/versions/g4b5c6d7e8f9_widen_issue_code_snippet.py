"""Widen issue code_snippet column from VARCHAR(1000) to VARCHAR(5000)

Revision ID: g4b5c6d7e8f9
Revises: f3a4b5c6d7e8
Create Date: 2026-03-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = 'g4b5c6d7e8f9'
down_revision: Union[str, Sequence[str], None] = 'f3a4b5c6d7e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        'indexing_task_issues',
        'code_snippet',
        type_=sa.VARCHAR(5000),
        existing_type=sa.VARCHAR(1000),
        schema=settings.database_schema,
    )


def downgrade() -> None:
    op.alter_column(
        'indexing_task_issues',
        'code_snippet',
        type_=sa.VARCHAR(1000),
        existing_type=sa.VARCHAR(5000),
        schema=settings.database_schema,
    )
