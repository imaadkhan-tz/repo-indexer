"""
Indexing Task File entity - per-file tracking for resumable processing.
"""
from datetime import datetime
from enum import Enum
from typing import Optional, TYPE_CHECKING
from uuid import UUID

from sqlmodel import Field, Relationship, Column
from sqlalchemy import DateTime

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .indexing_task import IndexingTask


class FileProcessingStatus(str, Enum):
    """Status enum for file processing."""
    PENDING = "PENDING"
    PARSING = "PARSING"
    PARSED = "PARSED"
    EMBEDDING = "EMBEDDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class FileChangeStatus(str, Enum):
    """Change status relative to the previous task."""
    NEW = "NEW"
    MODIFIED = "MODIFIED"
    UNCHANGED = "UNCHANGED"
    DELETED = "DELETED"
    RENAMED = "RENAMED"


class IndexingTaskFile(BaseEntityMixin, table=True):
    """
    Represents a file being processed in an indexing task.
    
    Enables resumable processing by tracking individual file status.
    If processing fails, only pending files need to be reprocessed.
    """
    __tablename__ = "indexing_task_files"
    __table_args__ = {"schema": settings.database_schema}

    # Foreign Key
    task_id: UUID = Field(foreign_key=f"{settings.database_schema}.indexing_tasks.id", nullable=False, index=True)
    
    # File Information
    file_path: str = Field(nullable=False, max_length=2000)
    language: Optional[str] = Field(default=None, max_length=50)
    file_hash: Optional[str] = Field(default=None, max_length=64)  # SHA-256
    file_size: Optional[int] = Field(default=None)
    line_count: Optional[int] = Field(default=None)
    
    # Processing State
    status: str = Field(
        default=FileProcessingStatus.PENDING.value,
        nullable=False,
        index=True,
        max_length=50
    )
    
    # Results
    node_count: Optional[int] = Field(default=0)
    edge_count: Optional[int] = Field(default=0)
    issue_count: Optional[int] = Field(default=0)
    
    # Error Information
    error_message: Optional[str] = Field(default=None, max_length=2000)
    
    # Timing
    processed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=False))
    processing_duration_ms: Optional[int] = Field(default=None)
    
    # Diff-based re-indexing
    change_status: Optional[str] = Field(
        default=None,
        max_length=20,
    )
    impacted_by_dependency: bool = Field(
        default=False,
        description="True if this file was re-analyzed because a dependency changed (not the file itself)",
    )

    # Relationship
    task: "IndexingTask" = Relationship(back_populates="files")
