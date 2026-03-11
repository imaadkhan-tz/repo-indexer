"""
Entity models package.
"""
from .base import BaseEntityMixin
from .indexing_task import IndexingTask, IndexingTaskStatus
from .indexing_task_file import IndexingTaskFile, FileProcessingStatus, FileChangeStatus
from .indexing_task_file_dependency import IndexingTaskFileDependency
from .indexing_task_node import IndexingTaskNode
from .indexing_task_edge import IndexingTaskEdge
from .indexing_task_issue import IndexingTaskIssue, IssueSeverity
from .embedding_cache import EmbeddingCacheEntry

# GitHub Integration entities
from .user_settings import UserSettings
from .github_source import GitHubSource, GitHubSourceType, GitHubSourceSyncStatus
from .workspace import Workspace
from .repository import Repository, RepositorySourceType
from .workspace_repository import WorkspaceRepository

__all__ = [
    "BaseEntityMixin",
    "IndexingTask",
    "IndexingTaskStatus",
    "IndexingTaskFile",
    "FileProcessingStatus",
    "FileChangeStatus",
    "IndexingTaskFileDependency",
    "IndexingTaskNode",
    "IndexingTaskEdge",
    "IndexingTaskIssue",
    "IssueSeverity",
    # GitHub Integration entities
    "UserSettings",
    "GitHubSource",
    "GitHubSourceType",
    "GitHubSourceSyncStatus",
    "Workspace",
    "Repository",
    "RepositorySourceType",
    "WorkspaceRepository",
    "EmbeddingCacheEntry",
]
