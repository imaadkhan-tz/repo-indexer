"""
Pydantic schemas for GitHub source API routes.
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID

from pydantic import BaseModel, Field


# ============================================================
# Request Schemas
# ============================================================

class DiscoverSourcesRequest(BaseModel):
    """Request to discover GitHub sources using a token."""

    github_token: Optional[str] = Field(
        default=None,
        min_length=1,
        description="GitHub Personal Access Token. If not provided, uses global token from user settings."
    )


class AddSourceRequest(BaseModel):
    """Request to add a GitHub source."""

    source_type: str = Field(
        ...,
        description="Source type: 'organization' or 'user'"
    )
    github_id: int = Field(
        ...,
        description="GitHub's numeric ID for the source"
    )
    login: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="GitHub login/username"
    )
    name: Optional[str] = Field(
        default=None,
        max_length=255,
        description="Display name"
    )
    avatar_url: Optional[str] = Field(
        default=None,
        description="Avatar URL"
    )
    html_url: Optional[str] = Field(
        default=None,
        description="Web URL"
    )
    description: Optional[str] = Field(
        default=None,
        description="Description"
    )
    override_token: Optional[str] = Field(
        default=None,
        description="Override token for this source"
    )


class UpdateSourceRequest(BaseModel):
    """Request to update a GitHub source."""

    name: Optional[str] = Field(
        default=None,
        max_length=255,
        description="New display name"
    )
    override_token: Optional[str] = Field(
        default=None,
        description="New override token (empty string to clear)"
    )


class SyncRepositoriesRequest(BaseModel):
    """Request to sync repositories from a source."""

    github_token: Optional[str] = Field(
        default=None,
        description="Optional token to use for sync (otherwise resolved)"
    )


# ============================================================
# Response Schemas
# ============================================================

class DiscoveredUserSource(BaseModel):
    """Discovered user source from GitHub."""

    source_type: str
    github_id: int
    login: str
    name: str
    avatar_url: Optional[str]
    html_url: Optional[str]
    description: Optional[str]
    public_repos: int
    total_private_repos: int


class DiscoveredOrgSource(BaseModel):
    """Discovered organization source from GitHub."""

    source_type: str
    github_id: int
    login: str
    name: str
    avatar_url: Optional[str]
    html_url: Optional[str]
    description: Optional[str]


class DiscoverSourcesResponse(BaseModel):
    """Response for discovering GitHub sources."""

    user: DiscoveredUserSource
    organizations: List[DiscoveredOrgSource]


class GitHubSourceResponse(BaseModel):
    """Response for a GitHub source."""

    id: UUID
    user_id: str
    source_type: str
    github_id: int
    name: str
    login: str
    avatar_url: Optional[str]
    html_url: Optional[str]
    description: Optional[str]
    has_override_token: bool
    last_synced_at: Optional[datetime]
    sync_status: str
    sync_error: Optional[str]
    repo_count: int
    created_on: datetime
    modified_on: datetime

    class Config:
        from_attributes = True


class GitHubSourceListResponse(BaseModel):
    """Response for list of GitHub sources."""

    sources: List[GitHubSourceResponse]
    total: int
    page: int
    limit: int


class SyncResultResponse(BaseModel):
    """Response for repository sync result."""

    source_id: UUID
    created: int
    updated: int
    removed: int
    total: int


class ErrorResponse(BaseModel):
    """Error response."""

    detail: str
    error_code: Optional[str] = None
