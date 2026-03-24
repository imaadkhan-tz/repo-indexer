"""
Indexing Task Issue entity - code quality issues detected during analysis.
"""
from enum import Enum
from typing import Optional, TYPE_CHECKING
from uuid import UUID

from sqlmodel import Field, Relationship

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .indexing_task import IndexingTask


class IssueSeverity(str, Enum):
    """Severity levels for code issues."""
    INFO = "INFO"
    LOW = "LOW"
    WARNING = "WARNING"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class IndexingTaskIssue(BaseEntityMixin, table=True):
    """
    Represents a code quality issue detected during analysis.
    
    Issues can be things like:
    - Unused imports
    - Missing docstrings
    - Circular dependencies
    - Naming convention violations
    - Complexity warnings
    """
    __tablename__ = "indexing_task_issues"
    __table_args__ = {"schema": settings.database_schema}

    # Foreign Keys
    task_id: UUID = Field(
        foreign_key=f"{settings.database_schema}.indexing_tasks.id",
        nullable=False,
        index=True
    )
    file_id: Optional[UUID] = Field(
        foreign_key=f"{settings.database_schema}.indexing_task_files.id",
        default=None,
        index=True
    )
    
    # Issue Details
    issue_type: str = Field(nullable=False, max_length=100, index=True)
    severity: str = Field(
        default=IssueSeverity.LOW.value,
        nullable=False,
        max_length=20
    )
    message: str = Field(nullable=False, max_length=2000)
    
    # Location
    file_path: Optional[str] = Field(default=None, max_length=2000)
    line_number: Optional[int] = Field(default=None)
    column_number: Optional[int] = Field(default=None)
    
    # Code Context
    code_snippet: Optional[str] = Field(default=None, max_length=5000)
    
    # Relationship
    task: "IndexingTask" = Relationship(back_populates="issues")
