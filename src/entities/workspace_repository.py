"""
WorkspaceRepository entity - junction table for workspace-repository M:N relationship.
"""
from datetime import datetime, timezone
from typing import Optional, TYPE_CHECKING
from uuid import UUID

from sqlmodel import Field, Relationship, Column
from sqlalchemy import DateTime

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .workspace import Workspace
    from .repository import Repository


def utcnow() -> datetime:
    """Get current UTC datetime."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class WorkspaceRepository(BaseEntityMixin, table=True):
    """
    Junction table for workspace-repository many-to-many relationship.

    Allows a repository to be in multiple workspaces and
    tracks when it was added.
    """
    __tablename__ = "workspace_repositories"
    __table_args__ = {"schema": settings.database_schema}

    # Foreign keys
    workspace_id: UUID = Field(
        nullable=False,
        foreign_key=f"{settings.database_schema}.workspaces.id",
        index=True
    )
    repository_id: UUID = Field(
        nullable=False,
        foreign_key=f"{settings.database_schema}.repositories.id",
        index=True
    )

    # When the repository was added to the workspace
    added_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=False),
    )

    # Relationships
    workspace: Optional["Workspace"] = Relationship(back_populates="workspace_repositories")
    repository: Optional["Repository"] = Relationship(back_populates="workspace_repositories")
