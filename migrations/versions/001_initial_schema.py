"""Initial schema for indexer service

Revision ID: 001_initial_schema
Revises: 
Create Date: 2024-12-18

"""
from typing import Sequence, Union
import sqlmodel
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from src.utils.settings import settings

# revision identifiers, used by Alembic.
revision: str = '001_initial_schema'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

schema = settings.database_schema


def upgrade() -> None:
    """Create all tables for the indexer service."""
    
    # Create indexing_tasks table
    op.create_table('indexing_tasks',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),
        
        # Input Parameters
        sa.Column('repo_name', sqlmodel.sql.sqltypes.AutoString(length=500), nullable=False),
        sa.Column('repo_url', sqlmodel.sql.sqltypes.AutoString(length=1000), nullable=False),
        sa.Column('branch_name', sqlmodel.sql.sqltypes.AutoString(length=500), nullable=True),
        sa.Column('github_token_encrypted', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=True),
        
        # Processing State
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False, default='PENDING'),
        sa.Column('current_step', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=True),
        sa.Column('progress_percent', sa.Integer(), nullable=False, default=0),
        
        # Clone Information
        sa.Column('clone_path', sqlmodel.sql.sqltypes.AutoString(length=1000), nullable=True),
        sa.Column('detected_languages', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        
        # Statistics
        sa.Column('total_files', sa.Integer(), nullable=True),
        sa.Column('processed_files', sa.Integer(), nullable=True, default=0),
        sa.Column('total_nodes', sa.Integer(), nullable=True),
        sa.Column('total_edges', sa.Integer(), nullable=True),
        sa.Column('total_issues', sa.Integer(), nullable=True),
        
        # Error Information
        sa.Column('error_message', sqlmodel.sql.sqltypes.AutoString(length=5000), nullable=True),
        sa.Column('error_step', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=True),
        sa.Column('error_details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        
        # Retry Information
        sa.Column('retry_count', sa.Integer(), nullable=False, default=0),
        sa.Column('max_retries', sa.Integer(), nullable=False, default=3),
        
        # Timing
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        
        # Worker Assignment
        sa.Column('worker_id', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=True),
        sa.Column('locked_at', sa.DateTime(timezone=True), nullable=True),
        
        sa.PrimaryKeyConstraint('id'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_indexing_tasks_id', 'indexing_tasks', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_tasks_status', 'indexing_tasks', ['status'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_tasks_repo_name', 'indexing_tasks', ['repo_name'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_tasks_repo_url', 'indexing_tasks', ['repo_url'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_tasks_created_on', 'indexing_tasks', ['created_on'], unique=False, schema=schema)
    
    # Create indexing_task_files table
    op.create_table('indexing_task_files',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),
        
        # Foreign Key
        sa.Column('task_id', sa.Uuid(), nullable=False),
        
        # File Information
        sa.Column('file_path', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=False),
        sa.Column('language', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=True),
        sa.Column('file_hash', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=True),
        sa.Column('file_size', sa.Integer(), nullable=True),
        sa.Column('line_count', sa.Integer(), nullable=True),
        
        # Processing State
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False, default='PENDING'),
        
        # Results
        sa.Column('node_count', sa.Integer(), nullable=True, default=0),
        sa.Column('edge_count', sa.Integer(), nullable=True, default=0),
        sa.Column('issue_count', sa.Integer(), nullable=True, default=0),
        
        # Error Information
        sa.Column('error_message', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=True),
        
        # Timing
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('processing_duration_ms', sa.Integer(), nullable=True),
        
        sa.ForeignKeyConstraint(['task_id'], [f'{schema}.indexing_tasks.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_indexing_task_files_id', 'indexing_task_files', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_files_task_id', 'indexing_task_files', ['task_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_files_status', 'indexing_task_files', ['status'], unique=False, schema=schema)
    
    # Create indexing_task_nodes table
    op.create_table('indexing_task_nodes',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),
        
        # Foreign Keys
        sa.Column('task_id', sa.Uuid(), nullable=False),
        sa.Column('file_id', sa.Uuid(), nullable=True),
        
        # Node Identification
        sa.Column('node_id', sqlmodel.sql.sqltypes.AutoString(length=500), nullable=False),
        sa.Column('node_type', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=500), nullable=False),
        sa.Column('qualified_name', sqlmodel.sql.sqltypes.AutoString(length=1000), nullable=True),
        
        # Location Information
        sa.Column('file_path', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=True),
        sa.Column('start_line', sa.Integer(), nullable=True),
        sa.Column('end_line', sa.Integer(), nullable=True),
        
        # Code Content
        sa.Column('code_snippet', sa.Text(), nullable=True),
        sa.Column('docstring', sa.Text(), nullable=True),
        
        # Language
        sa.Column('language', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=True),
        
        # Additional Properties
        sa.Column('properties', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        
        # Embedding
        sa.Column('embedding_vector', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('embedding_text', sa.Text(), nullable=True),
        
        # Sync Status
        sa.Column('pushed_to_neo4j', sa.Boolean(), nullable=False, default=False),
        sa.Column('pushed_to_qdrant', sa.Boolean(), nullable=False, default=False),
        
        sa.ForeignKeyConstraint(['task_id'], [f'{schema}.indexing_tasks.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['file_id'], [f'{schema}.indexing_task_files.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_indexing_task_nodes_id', 'indexing_task_nodes', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_nodes_task_id', 'indexing_task_nodes', ['task_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_nodes_file_id', 'indexing_task_nodes', ['file_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_nodes_node_id', 'indexing_task_nodes', ['node_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_nodes_node_type', 'indexing_task_nodes', ['node_type'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_nodes_pushed_to_neo4j', 'indexing_task_nodes', ['pushed_to_neo4j'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_nodes_pushed_to_qdrant', 'indexing_task_nodes', ['pushed_to_qdrant'], unique=False, schema=schema)
    
    # Create indexing_task_edges table
    op.create_table('indexing_task_edges',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),
        
        # Foreign Key
        sa.Column('task_id', sa.Uuid(), nullable=False),
        
        # Edge Definition
        sa.Column('source_node_id', sqlmodel.sql.sqltypes.AutoString(length=500), nullable=False),
        sa.Column('target_node_id', sqlmodel.sql.sqltypes.AutoString(length=500), nullable=False),
        sa.Column('edge_type', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False),
        
        # Additional Properties
        sa.Column('properties', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        
        # Sync Status
        sa.Column('pushed_to_neo4j', sa.Boolean(), nullable=False, default=False),
        
        sa.ForeignKeyConstraint(['task_id'], [f'{schema}.indexing_tasks.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_indexing_task_edges_id', 'indexing_task_edges', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_edges_task_id', 'indexing_task_edges', ['task_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_edges_source_node_id', 'indexing_task_edges', ['source_node_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_edges_target_node_id', 'indexing_task_edges', ['target_node_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_edges_edge_type', 'indexing_task_edges', ['edge_type'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_edges_pushed_to_neo4j', 'indexing_task_edges', ['pushed_to_neo4j'], unique=False, schema=schema)
    
    # Create indexing_task_issues table
    op.create_table('indexing_task_issues',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, default=True),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_on', sa.DateTime(timezone=True), nullable=False),
        sa.Column('modified_on', sa.DateTime(timezone=True), nullable=False),
        
        # Foreign Keys
        sa.Column('task_id', sa.Uuid(), nullable=False),
        sa.Column('file_id', sa.Uuid(), nullable=True),
        
        # Issue Details
        sa.Column('issue_type', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=False),
        sa.Column('severity', sqlmodel.sql.sqltypes.AutoString(length=20), nullable=False, default='LOW'),
        sa.Column('message', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=False),
        
        # Location
        sa.Column('file_path', sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=True),
        sa.Column('line_number', sa.Integer(), nullable=True),
        sa.Column('column_number', sa.Integer(), nullable=True),
        
        # Code Context
        sa.Column('code_snippet', sqlmodel.sql.sqltypes.AutoString(length=1000), nullable=True),
        
        sa.ForeignKeyConstraint(['task_id'], [f'{schema}.indexing_tasks.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['file_id'], [f'{schema}.indexing_task_files.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        schema=schema
    )
    op.create_index(f'ix_{schema}_indexing_task_issues_id', 'indexing_task_issues', ['id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_issues_task_id', 'indexing_task_issues', ['task_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_issues_file_id', 'indexing_task_issues', ['file_id'], unique=False, schema=schema)
    op.create_index(f'ix_{schema}_indexing_task_issues_issue_type', 'indexing_task_issues', ['issue_type'], unique=False, schema=schema)


def downgrade() -> None:
    """Drop all tables for the indexer service."""
    
    # Drop in reverse order due to foreign key constraints
    op.drop_index(f'ix_{schema}_indexing_task_issues_issue_type', table_name='indexing_task_issues', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_issues_file_id', table_name='indexing_task_issues', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_issues_task_id', table_name='indexing_task_issues', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_issues_id', table_name='indexing_task_issues', schema=schema)
    op.drop_table('indexing_task_issues', schema=schema)
    
    op.drop_index(f'ix_{schema}_indexing_task_edges_pushed_to_neo4j', table_name='indexing_task_edges', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_edges_edge_type', table_name='indexing_task_edges', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_edges_target_node_id', table_name='indexing_task_edges', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_edges_source_node_id', table_name='indexing_task_edges', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_edges_task_id', table_name='indexing_task_edges', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_edges_id', table_name='indexing_task_edges', schema=schema)
    op.drop_table('indexing_task_edges', schema=schema)
    
    op.drop_index(f'ix_{schema}_indexing_task_nodes_pushed_to_qdrant', table_name='indexing_task_nodes', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_nodes_pushed_to_neo4j', table_name='indexing_task_nodes', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_nodes_node_type', table_name='indexing_task_nodes', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_nodes_node_id', table_name='indexing_task_nodes', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_nodes_file_id', table_name='indexing_task_nodes', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_nodes_task_id', table_name='indexing_task_nodes', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_nodes_id', table_name='indexing_task_nodes', schema=schema)
    op.drop_table('indexing_task_nodes', schema=schema)
    
    op.drop_index(f'ix_{schema}_indexing_task_files_status', table_name='indexing_task_files', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_files_task_id', table_name='indexing_task_files', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_task_files_id', table_name='indexing_task_files', schema=schema)
    op.drop_table('indexing_task_files', schema=schema)
    
    op.drop_index(f'ix_{schema}_indexing_tasks_created_on', table_name='indexing_tasks', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_tasks_repo_url', table_name='indexing_tasks', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_tasks_repo_name', table_name='indexing_tasks', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_tasks_status', table_name='indexing_tasks', schema=schema)
    op.drop_index(f'ix_{schema}_indexing_tasks_id', table_name='indexing_tasks', schema=schema)
    op.drop_table('indexing_tasks', schema=schema)
