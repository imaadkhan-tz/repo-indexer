"""
Aggregated route models for easier imports.

This module re-exports all Pydantic schemas from the route modules
for convenient access.

Usage:
    from src.routes.models import RepositoryResponse, WorkspaceResponse
"""

# User Settings
from ..user_settings.schemas import (
    UserSettingsResponse,
    UpdateUserSettingsRequest,
)

# Repositories
from ..repositories.schemas import (
    CreateRepositoryRequest,
    UpdateRepositoryRequest,
    CreateTaskForRepositoryRequest,
    RepositoryResponse,
    RepositoryDetailResponse,
    RepositoryListResponse,
    BranchInfo,
    BranchListResponse,
    TokenSourceInfo,
    TaskSummary,
    WorkspaceSummary,
)

# GitHub Sources
from ..github_sources.schemas import (
    DiscoverSourcesRequest,
    DiscoverSourcesResponse,
    DiscoveredUserSource,
    DiscoveredOrgSource,
    AddSourceRequest,
    UpdateSourceRequest,
    SyncRepositoriesRequest,
    GitHubSourceResponse,
    GitHubSourceListResponse,
    SyncResultResponse,
)

# Workspaces
from ..workspaces.schemas import (
    CreateWorkspaceRequest,
    UpdateWorkspaceRequest,
    AddRepositoryRequest,
    WorkspaceResponse,
    WorkspaceListResponse,
    WorkspaceRepositoryResponse,
    WorkspaceRepositoriesResponse,
)

__all__ = [
    # User Settings
    "UserSettingsResponse",
    "UpdateUserSettingsRequest",
    # Repositories
    "CreateRepositoryRequest",
    "UpdateRepositoryRequest",
    "CreateTaskForRepositoryRequest",
    "RepositoryResponse",
    "RepositoryDetailResponse",
    "RepositoryListResponse",
    "BranchInfo",
    "BranchListResponse",
    "TokenSourceInfo",
    "TaskSummary",
    "WorkspaceSummary",
    # GitHub Sources
    "DiscoverSourcesRequest",
    "DiscoverSourcesResponse",
    "DiscoveredUserSource",
    "DiscoveredOrgSource",
    "AddSourceRequest",
    "UpdateSourceRequest",
    "SyncRepositoriesRequest",
    "GitHubSourceResponse",
    "GitHubSourceListResponse",
    "SyncResultResponse",
    # Workspaces
    "CreateWorkspaceRequest",
    "UpdateWorkspaceRequest",
    "AddRepositoryRequest",
    "WorkspaceResponse",
    "WorkspaceListResponse",
    "WorkspaceRepositoryResponse",
    "WorkspaceRepositoriesResponse",
]
