"""
Repository entity - unified registry for all repositories.
"""
from datetime import datetime
from enum import Enum
from typing import Optional, List, TYPE_CHECKING
from uuid import UUID

from sqlmodel import Field, Relationship

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .github_source import GitHubSource
    from .workspace_repository import WorkspaceRepository
    from .indexing_task import IndexingTask


class RepositorySourceType(str, Enum):
    """Source type for repository."""
    GITHUB_SYNC = "github_sync"
    STANDALONE = "standalone"


class Repository(BaseEntityMixin, table=True):
    """
    Unified repository registry from all sources.

    Can be:
    - Synced from a GitHub source (organization/user)
    - Manually added as standalone
    """
    __tablename__ = "repositories"
    __table_args__ = {"schema": settings.database_schema}

    # User who owns this repository
    user_id: str = Field(nullable=False, index=True, max_length=255)

    # Source reference (if synced from GitHub source)
    github_source_id: Optional[UUID] = Field(
        default=None,
        foreign_key=f"{settings.database_schema}.github_sources.id",
        index=True
    )

    # GitHub metadata
    github_id: Optional[int] = Field(default=None, index=True)
    name: str = Field(nullable=False, max_length=255)
    full_name: Optional[str] = Field(default=None, max_length=500, index=True)
    url: str = Field(nullable=False)  # Clone URL
    html_url: Optional[str] = Field(default=None)
    description: Optional[str] = Field(default=None)
    default_branch: str = Field(default="main", max_length=255)
    is_private: bool = Field(default=False)
    is_fork: bool = Field(default=False)
    is_archived: bool = Field(default=False)
    language: Optional[str] = Field(default=None, max_length=100)
    stars_count: int = Field(default=0)
    forks_count: int = Field(default=0)

    # Source tracking
    source_type: str = Field(nullable=False, max_length=50, index=True)
    is_manually_added: bool = Field(default=False)

    # Override token (encrypted)
    override_token: Optional[str] = Field(default=None)

    # Sync metadata
    last_synced_at: Optional[datetime] = Field(default=None)
    github_updated_at: Optional[datetime] = Field(default=None)
    github_pushed_at: Optional[datetime] = Field(default=None)

    # Relationships
    github_source: Optional["GitHubSource"] = Relationship(back_populates="repositories")
    workspace_repositories: List["WorkspaceRepository"] = Relationship(back_populates="repository")
    indexing_tasks: List["IndexingTask"] = Relationship(back_populates="repository")

    @property
    def has_override_token(self) -> bool:
        """Check if repository has an override token configured."""
        return self.override_token is not None and len(self.override_token) > 0

    @property
    def source_type_enum(self) -> RepositorySourceType:
        """Get source type as enum."""
        return RepositorySourceType(self.source_type)

    @property
    def is_github_synced(self) -> bool:
        """Check if repository was synced from GitHub."""
        return self.source_type == RepositorySourceType.GITHUB_SYNC.value

    @property
    def is_standalone(self) -> bool:
        """Check if repository is standalone (manually added)."""
        return self.source_type == RepositorySourceType.STANDALONE.value
