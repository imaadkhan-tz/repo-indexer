"""Add GitHub integration tables

Revision ID: c9a1b2d3e4f5
Revises: b8db7fcab05e
Create Date: 2025-01-27

"""
from typing import Sequence, Union
import sqlmodel
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = 'c9a1b2d3e4f5'
down_revision: Union[str, Sequence[str], None] = 'b8db7fcab05e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

schema = settings.database_schema


def upgrade() -> None:
    """Create GitHub integration tables."""

    # ============================================
    # Create user_settings table
    # ============================================
    op.create_table(
        'user_settings',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),

        sa.Column('user_id', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('global_github_token', sa.Text(), nullable=True),
        sa.Column('default_branch_preference', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=False, default='main'),

        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', name=f'uq_{schema}_user_settings_user_id'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_user_settings_id', 'user_settings', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_user_settings_user_id', 'user_settings', ['user_id'], unique=False, schema=schema)

    # ============================================
    # Create github_sources table
    # ============================================
    op.create_table(
        'github_sources',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),

        sa.Column('user_id', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('source_type', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False),
        sa.Column('github_id', sa.BigInteger(), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('login', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('avatar_url', sa.Text(), nullable=True),
        sa.Column('html_url', sa.Text(), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('override_token', sa.Text(), nullable=True),
        sa.Column('last_synced_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('sync_status', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False, default='pending'),
        sa.Column('sync_error', sa.Text(), nullable=True),
        sa.Column('repo_count', sa.Integer(), nullable=False, default=0),

        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'github_id', name=f'uq_{schema}_github_sources_user_github'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_github_sources_id', 'github_sources', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_github_sources_user_id', 'github_sources', ['user_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_github_sources_github_id', 'github_sources', ['github_id'], unique=False, schema=schema)

    # ============================================
    # Create workspaces table
    # ============================================
    op.create_table(
        'workspaces',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),

        sa.Column('user_id', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('color', sqlmodel.sql.sqltypes.AutoString(length=7), nullable=True),
        sa.Column('override_token', sa.Text(), nullable=True),

        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'name', name=f'uq_{schema}_workspaces_user_name'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_workspaces_id', 'workspaces', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_workspaces_user_id', 'workspaces', ['user_id'], unique=False, schema=schema)

    # ============================================
    # Create repositories table
    # ============================================
    op.create_table(
        'repositories',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),

        sa.Column('user_id', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),

        # Source reference
        sa.Column('github_source_id', sa.Uuid(), nullable=True),

        # GitHub metadata
        sa.Column('github_id', sa.BigInteger(), nullable=True),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False),
        sa.Column('full_name', sqlmodel.sql.sqltypes.AutoString(length=500), nullable=True),
        sa.Column('url', sa.Text(), nullable=False),
        sa.Column('html_url', sa.Text(), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('default_branch', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=False, default='main'),
        sa.Column('is_private', sa.Boolean(), nullable=False, default=False),
        sa.Column('is_fork', sa.Boolean(), nullable=False, default=False),
        sa.Column('is_archived', sa.Boolean(), nullable=False, default=False),
        sa.Column('language', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=True),
        sa.Column('stars_count', sa.Integer(), nullable=False, default=0),
        sa.Column('forks_count', sa.Integer(), nullable=False, default=0),

        # Source tracking
        sa.Column('source_type', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False),
        sa.Column('is_manually_added', sa.Boolean(), nullable=False, default=False),

        # Token override
        sa.Column('override_token', sa.Text(), nullable=True),

        # Sync metadata
        sa.Column('last_synced_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('github_updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('github_pushed_at', sa.DateTime(timezone=True), nullable=True),

        sa.ForeignKeyConstraint(['github_source_id'], [f'{schema}.github_sources.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'url', name=f'uq_{schema}_repositories_user_url'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_repositories_id', 'repositories', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_repositories_user_id', 'repositories', ['user_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_repositories_github_source_id', 'repositories', ['github_source_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_repositories_github_id', 'repositories', ['github_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_repositories_source_type', 'repositories', ['source_type'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_repositories_full_name', 'repositories', ['full_name'], unique=False, schema=schema)

    # ============================================
    # Create workspace_repositories junction table
    # ============================================
    op.create_table(
        'workspace_repositories',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),

        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        sa.Column('repository_id', sa.Uuid(), nullable=False),
        sa.Column('added_at', sa.DateTime(timezone=True), nullable=False),

        sa.ForeignKeyConstraint(['workspace_id'], [f'{schema}.workspaces.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['repository_id'], [f'{schema}.repositories.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workspace_id', 'repository_id', name=f'uq_{schema}_workspace_repositories'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_workspace_repositories_id', 'workspace_repositories', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_workspace_repositories_workspace_id', 'workspace_repositories', ['workspace_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_workspace_repositories_repository_id', 'workspace_repositories', ['repository_id'], unique=False, schema=schema)

    # ============================================
    # Add repository_id to indexing_tasks table
    # ============================================
    op.add_column(
        'indexing_tasks',
        sa.Column('repository_id', sa.Uuid(), nullable=True),
        schema=schema
    )
    op.create_foreign_key(
        f'fk_{schema}_indexing_tasks_repository_id',
        'indexing_tasks',
        'repositories',
        ['repository_id'],
        ['id'],
        source_schema=schema,
        referent_schema=schema,
        ondelete='SET NULL'
    )
    op.create_index(
        f'ix_{schema}_indexing_tasks_repository_id',
        'indexing_tasks',
        ['repository_id'],
        unique=False,
        schema=schema
    )


def downgrade() -> None:
    """Drop GitHub integration tables."""

    # Remove repository_id from indexing_tasks
    op.drop_index(f'ix_{schema}_indexing_tasks_repository_id', table_name='indexing_tasks', schema=schema)
    op.drop_constraint(f'fk_{schema}_indexing_tasks_repository_id', 'indexing_tasks', schema=schema, type_='foreignkey')
    op.drop_column('indexing_tasks', 'repository_id', schema=schema)

    # Drop workspace_repositories
    op.drop_index(f'ix_{schema}_workspace_repositories_repository_id', table_name='workspace_repositories', schema=schema)
    op.drop_index(f'ix_{schema}_workspace_repositories_workspace_id', table_name='workspace_repositories', schema=schema)
    op.drop_index(f'ix_{schema}_workspace_repositories_id', table_name='workspace_repositories', schema=schema)
    op.drop_table('workspace_repositories', schema=schema)

    # Drop repositories
    op.drop_index(f'ix_{schema}_repositories_full_name', table_name='repositories', schema=schema)
    op.drop_index(f'ix_{schema}_repositories_source_type', table_name='repositories', schema=schema)
    op.drop_index(f'ix_{schema}_repositories_github_id', table_name='repositories', schema=schema)
    op.drop_index(f'ix_{schema}_repositories_github_source_id', table_name='repositories', schema=schema)
    op.drop_index(f'ix_{schema}_repositories_user_id', table_name='repositories', schema=schema)
    op.drop_index(f'ix_{schema}_repositories_id', table_name='repositories', schema=schema)
    op.drop_table('repositories', schema=schema)

    # Drop workspaces
    op.drop_index(f'ix_{schema}_workspaces_user_id', table_name='workspaces', schema=schema)
    op.drop_index(f'ix_{schema}_workspaces_id', table_name='workspaces', schema=schema)
    op.drop_table('workspaces', schema=schema)

    # Drop github_sources
    op.drop_index(f'ix_{schema}_github_sources_github_id', table_name='github_sources', schema=schema)
    op.drop_index(f'ix_{schema}_github_sources_user_id', table_name='github_sources', schema=schema)
    op.drop_index(f'ix_{schema}_github_sources_id', table_name='github_sources', schema=schema)
    op.drop_table('github_sources', schema=schema)

    # Drop user_settings
    op.drop_index(f'ix_{schema}_user_settings_user_id', table_name='user_settings', schema=schema)
    op.drop_index(f'ix_{schema}_user_settings_id', table_name='user_settings', schema=schema)
    op.drop_table('user_settings', schema=schema)
