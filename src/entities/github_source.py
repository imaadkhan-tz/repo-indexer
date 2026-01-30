"""
GitHub Source entity - represents a connected GitHub organization or user account.
"""
from datetime import datetime
from enum import Enum
from typing import Optional, List, TYPE_CHECKING

from sqlmodel import Field, Relationship

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .repository import Repository


class GitHubSourceType(str, Enum):
    """Type of GitHub source."""
    ORGANIZATION = "organization"
    USER = "user"


class GitHubSourceSyncStatus(str, Enum):
    """Sync status for GitHub source."""
    PENDING = "pending"
    SYNCING = "syncing"
    COMPLETED = "completed"
    FAILED = "failed"


class GitHubSource(BaseEntityMixin, table=True):
    """
    Represents a connected GitHub organization or user account.

    Used to sync repositories from GitHub and organize them by source.
    """
    __tablename__ = "github_sources"
    __table_args__ = {"schema": settings.database_schema}

    # User who connected this source
    user_id: str = Field(nullable=False, index=True, max_length=255)

    # Source type (organization or user account)
    source_type: str = Field(nullable=False, max_length=50)

    # GitHub's numeric ID (unique identifier)
    github_id: int = Field(nullable=False, index=True)

    # Display name
    name: str = Field(nullable=False, max_length=255)

    # GitHub login (username or org name)
    login: str = Field(nullable=False, max_length=255)

    # Avatar URL
    avatar_url: Optional[str] = Field(default=None)

    # Web URL to GitHub
    html_url: Optional[str] = Field(default=None)

    # Description
    description: Optional[str] = Field(default=None)

    # Override token for this source (encrypted)
    override_token: Optional[str] = Field(default=None)

    # Sync metadata
    last_synced_at: Optional[datetime] = Field(default=None)
    sync_status: str = Field(default=GitHubSourceSyncStatus.PENDING.value, max_length=50)
    sync_error: Optional[str] = Field(default=None)

    # Repository count
    repo_count: int = Field(default=0)

    # Relationships
    repositories: List["Repository"] = Relationship(back_populates="github_source")

    @property
    def has_override_token(self) -> bool:
        """Check if source has an override token configured."""
        return self.override_token is not None and len(self.override_token) > 0

    @property
    def source_type_enum(self) -> GitHubSourceType:
        """Get source type as enum."""
        return GitHubSourceType(self.source_type)

    @property
    def sync_status_enum(self) -> GitHubSourceSyncStatus:
        """Get sync status as enum."""
        return GitHubSourceSyncStatus(self.sync_status)
