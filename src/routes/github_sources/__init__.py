"""
GitHub sources routes module.
"""
from .github_source_routes import router as github_source_router
from .schemas import (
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

__all__ = [
    "github_source_router",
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
]
