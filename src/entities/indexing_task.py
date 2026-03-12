"""
Indexing Task entity - main task tracking table.
"""
from datetime import datetime
from enum import Enum
from typing import Optional, List, TYPE_CHECKING
from uuid import UUID

from sqlmodel import Field, Relationship, Column
from sqlalchemy import ForeignKey
from sqlalchemy import DateTime
from sqlalchemy.dialects.postgresql import JSONB

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .indexing_task_file import IndexingTaskFile
    from .indexing_task_node import IndexingTaskNode
    from .indexing_task_edge import IndexingTaskEdge
    from .indexing_task_issue import IndexingTaskIssue
    from .repository import Repository


class IndexingTaskStatus(str, Enum):
    """
    Status enum for indexing tasks.
    
    Represents the discrete steps in the indexing pipeline.
    """
    # Initial state
    PENDING = "PENDING"
    
    # Processing states (in order)
    CLONING = "CLONING"
    FILE_DISCOVERY = "FILE_DISCOVERY"
    PARSING = "PARSING"
    CROSS_REFERENCE = "CROSS_REFERENCE"
    ISSUE_DETECTION = "ISSUE_DETECTION"
    CLEARING_OLD_DATA = "CLEARING_OLD_DATA"
    SYNC_NEO4J = "SYNC_NEO4J"
    SYNC_QDRANT = "SYNC_QDRANT"
    CLEANUP = "CLEANUP"
    
    # Terminal states
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class IndexingTask(BaseEntityMixin, table=True):
    """
    Represents an indexing task for a repository.

    Tracks the entire lifecycle of repository indexing from request
    to completion, including intermediate state and error information.
    """
    __tablename__ = "indexing_tasks"
    __table_args__ = {"schema": settings.database_schema}

    # User Association
    user_id: str = Field(nullable=False, index=True, max_length=255)

    # Input Parameters
    repo_name: str = Field(nullable=False, index=True, max_length=500)
    repo_url: str = Field(nullable=False, index=True, max_length=1000)
    branch_name: Optional[str] = Field(default=None, max_length=500)
    github_token_encrypted: Optional[str] = Field(default=None, max_length=2000)
    
    # Processing State
    status: str = Field(
        default=IndexingTaskStatus.PENDING.value,
        nullable=False,
        index=True,
        max_length=50
    )
    current_step: Optional[str] = Field(default=None, max_length=100)
    progress_percent: int = Field(default=0, ge=0, le=100)
    
    # Clone Information
    clone_path: Optional[str] = Field(default=None, max_length=1000)
    detected_languages: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    
    # Statistics (populated during processing)
    total_files: Optional[int] = Field(default=None)
    processed_files: Optional[int] = Field(default=0)
    total_nodes: Optional[int] = Field(default=None)
    total_edges: Optional[int] = Field(default=None)
    total_issues: Optional[int] = Field(default=None)
    
    # Error Information
    error_message: Optional[str] = Field(default=None, max_length=5000)
    error_step: Optional[str] = Field(default=None, max_length=100)
    error_details: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    
    # Retry Information
    retry_count: int = Field(default=0, ge=0)
    
    # Timing
    started_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=False))
    completed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=False))
    
    # Worker Assignment
    worker_id: Optional[str] = Field(default=None, max_length=100)
    locked_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=False))

    # Repository Association (optional - for new repo-based workflow)
    repository_id: Optional[UUID] = Field(
        default=None,
        foreign_key=f"{settings.database_schema}.repositories.id",
        index=True
    )

    # Diff-based re-indexing fields
    previous_task_id: Optional[UUID] = Field(
        default=None,
        foreign_key=f"{settings.database_schema}.indexing_tasks.id",
        index=True,
    )
    base_commit: Optional[str] = Field(
        default=None,
        max_length=40,
    )
    is_incremental: bool = Field(
        default=False,
    )
    incremental_depth: int = Field(
        default=0,
        ge=0,
    )
    force_full_reindex: bool = Field(
        default=False,
    )
    commit_hash: Optional[str] = Field(
        default=None,
        max_length=40,
    )

    # Incremental run metrics (Phase 3)
    incremental_metrics: Optional[dict] = Field(
        default=None,
        sa_column=Column(JSONB),
    )

    # Relationships
    files: List["IndexingTaskFile"] = Relationship(back_populates="task")
    nodes: List["IndexingTaskNode"] = Relationship(back_populates="task")
    edges: List["IndexingTaskEdge"] = Relationship(back_populates="task")
    issues: List["IndexingTaskIssue"] = Relationship(back_populates="task")
    repository: Optional["Repository"] = Relationship(back_populates="indexing_tasks")

    @property
    def is_terminal(self) -> bool:
        """Check if task is in a terminal state."""
        return self.status in [
            IndexingTaskStatus.COMPLETED.value,
            IndexingTaskStatus.FAILED.value,
            IndexingTaskStatus.CANCELLED.value
        ]

    @property
    def is_retryable(self) -> bool:
        """Check if task can be retried (always allow retry)."""
        return self.status == IndexingTaskStatus.FAILED.value
