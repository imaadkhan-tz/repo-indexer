"""
Indexing Task File Dependency entity - file-level import relationship tracking.

Stores which files import from which files, enabling transitive dependency
expansion during incremental re-indexing (Phase 2).
"""
from uuid import UUID

from sqlmodel import Field

from .base import BaseEntityMixin
from ..utils.settings import settings


class IndexingTaskFileDependency(BaseEntityMixin, table=True):
    """
    Represents a file-level import dependency.

    source_file_path imports from target_file_path.
    Persisted per task so the next incremental run can use the
    previous task's dependency graph to expand the changed set.
    """
    __tablename__ = "indexing_task_file_dependencies"
    __table_args__ = {"schema": settings.database_schema}

    task_id: UUID = Field(
        foreign_key=f"{settings.database_schema}.indexing_tasks.id",
        nullable=False,
        index=True,
    )
    # The file that contains the import statement
    source_file_path: str = Field(nullable=False, max_length=2000)
    # The file being imported from
    target_file_path: str = Field(nullable=False, max_length=2000)
