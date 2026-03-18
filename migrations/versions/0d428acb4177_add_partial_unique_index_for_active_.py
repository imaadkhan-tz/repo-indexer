"""add partial unique index for active tasks

Revision ID: 0d428acb4177
Revises: f3a4b5c6d7e8
Create Date: 2026-03-17 21:21:54.007472

"""
from typing import Sequence, Union
import sqlmodel
from alembic import op
import sqlalchemy as sa


from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = '0d428acb4177'
down_revision: Union[str, Sequence[str], None] = 'f3a4b5c6d7e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add partial unique indexes to prevent concurrent active tasks for the same repo+branch."""
    schema = settings.database_schema

    # Index on repository_id (for tasks with a linked repository)
    op.execute(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_task_per_repo_branch
        ON {schema}.indexing_tasks (user_id, repository_id, branch_name)
        WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
          AND is_deleted = false
          AND repository_id IS NOT NULL
    """)

    # Index on repo_url (for tasks without repository_id — covers the NULL case)
    op.execute(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_task_per_url_branch
        ON {schema}.indexing_tasks (user_id, repo_url, branch_name)
        WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
          AND is_deleted = false
          AND repository_id IS NULL
    """)


def downgrade() -> None:
    """Remove partial unique indexes."""
    op.execute("DROP INDEX IF EXISTS idx_one_active_task_per_repo_branch")
    op.execute("DROP INDEX IF EXISTS idx_one_active_task_per_url_branch")
