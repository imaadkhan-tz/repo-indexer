"""
Workspace entity - user-defined logical grouping of repositories.
"""
from typing import Optional, List, TYPE_CHECKING

from sqlmodel import Field, Relationship

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .workspace_repository import WorkspaceRepository


class Workspace(BaseEntityMixin, table=True):
    """
    User-defined logical grouping of repositories.

    Allows users to organize repositories from different sources
    into custom project-based groups.
    """
    __tablename__ = "workspaces"
    __table_args__ = {"schema": settings.database_schema}

    # User who owns this workspace
    user_id: str = Field(nullable=False, index=True, max_length=255)

    # Workspace name (unique per user)
    name: str = Field(nullable=False, max_length=255)

    # Optional description
    description: Optional[str] = Field(default=None)

    # Hex color for UI display (e.g., '#FF5733')
    color: Optional[str] = Field(default=None, max_length=7)

    # Override token for this workspace (encrypted)
    override_token: Optional[str] = Field(default=None)

    # Relationships
    workspace_repositories: List["WorkspaceRepository"] = Relationship(back_populates="workspace")

    @property
    def has_override_token(self) -> bool:
        """Check if workspace has an override token configured."""
        return self.override_token is not None and len(self.override_token) > 0
