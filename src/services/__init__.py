"""
Services package.
"""
from .indexing_task_service import IndexingTaskService
from .user_settings_service import UserSettingsService
from .github_api_client import GitHubAPIClient, GitHubAPIError, GitHubRateLimitError
from .repository_service import RepositoryService, TokenSource
from .github_source_service import GitHubSourceService
from .workspace_service import WorkspaceService

# Singleton instances
indexing_task_service = IndexingTaskService()
user_settings_service = UserSettingsService()
repository_service = RepositoryService()
github_source_service = GitHubSourceService()
workspace_service = WorkspaceService()

__all__ = [
    # Services
    "IndexingTaskService",
    "UserSettingsService",
    "GitHubAPIClient",
    "GitHubAPIError",
    "GitHubRateLimitError",
    "RepositoryService",
    "TokenSource",
    "GitHubSourceService",
    "WorkspaceService",
    # Singleton instances
    "indexing_task_service",
    "user_settings_service",
    "repository_service",
    "github_source_service",
    "workspace_service",
]
