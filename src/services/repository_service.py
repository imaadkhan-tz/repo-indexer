"""
Repository Service - handles CRUD operations for repositories.
"""
import logging
import re
from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional, Tuple, Dict, Any
from uuid import UUID
from urllib.parse import urlparse

from sqlmodel import select, and_, func, desc, or_, col

from ..db.context import DbContext
from ..entities import (
    Repository,
    RepositorySourceType,
    UserSettings,
    IndexingTask,
    GitHubSource,
    Workspace,
    WorkspaceRepository,
)
from ..utils.encryption import token_encryption

logger = logging.getLogger(__name__)


class TokenSource(str, Enum):
    """Source of resolved GitHub token."""
    REPOSITORY = "repository"
    GITHUB_SOURCE = "github_source"
    WORKSPACE = "workspace"
    GLOBAL = "global"
    PROVIDED = "provided"


class RepositoryService:
    """
    Service for managing repositories.

    Handles repository CRUD operations, token resolution,
    and branch fetching.
    """

    @staticmethod
    def normalize_url(url: str) -> str:
        """
        Normalize a repository URL by stripping trailing '/', '.git', and lowercasing the host.

        Examples:
            https://github.com/org/repo.git  → https://github.com/org/repo
            https://github.com/org/repo/     → https://github.com/org/repo
            https://GitHub.com/org/repo.git/ → https://github.com/org/repo
        """
        url = url.strip().rstrip("/")
        if url.endswith(".git"):
            url = url[:-4]
        # Lowercase the scheme + host, preserve path casing
        parsed = urlparse(url)
        url = parsed._replace(
            scheme=parsed.scheme.lower(),
            netloc=parsed.netloc.lower(),
        ).geturl()
        return url

    @staticmethod
    def url_variants(url: str) -> list[str]:
        """Return normalized URL variants to match against (with and without .git)."""
        normalized = RepositoryService.normalize_url(url)
        return [normalized, normalized + ".git"]

    @staticmethod
    def extract_name_from_url(url: str) -> str:
        """
        Extract repository name from URL.

        Handles:
        - https://github.com/owner/repo.git
        - https://github.com/owner/repo
        - git@github.com:owner/repo.git

        Args:
            url: Repository URL

        Returns:
            Repository name
        """
        # Remove trailing .git and /
        url = url.rstrip('/').removesuffix('.git')

        # Handle SSH URLs (git@github.com:owner/repo)
        if url.startswith('git@'):
            match = re.search(r':(.+)/(.+)$', url)
            if match:
                return match.group(2)

        # Handle HTTPS URLs
        parsed = urlparse(url)
        path = parsed.path.strip('/')
        if '/' in path:
            return path.split('/')[-1]

        return path or "unknown"

    @staticmethod
    def extract_owner_from_url(url: str) -> Optional[str]:
        """
        Extract owner (org or user) from URL.

        Args:
            url: Repository URL

        Returns:
            Owner name or None
        """
        # Remove trailing .git and /
        url = url.rstrip('/').removesuffix('.git')

        # Handle SSH URLs
        if url.startswith('git@'):
            match = re.search(r':(.+)/(.+)$', url)
            if match:
                return match.group(1)

        # Handle HTTPS URLs
        parsed = urlparse(url)
        path = parsed.path.strip('/')
        parts = path.split('/')
        if len(parts) >= 2:
            return parts[-2]

        return None

    @staticmethod
    def build_full_name(url: str) -> Optional[str]:
        """
        Build full_name (owner/repo) from URL.

        Args:
            url: Repository URL

        Returns:
            Full name (owner/repo) or None
        """
        owner = RepositoryService.extract_owner_from_url(url)
        name = RepositoryService.extract_name_from_url(url)

        if owner and name:
            return f"{owner}/{name}"
        return None

    async def create_repository(
        self,
        user_id: str,
        url: str,
        name: Optional[str] = None,
        default_branch: str = "main",
        override_token: Optional[str] = None,
        github_source_id: Optional[UUID] = None,
        github_metadata: Optional[Dict[str, Any]] = None,
    ) -> Repository:
        """
        Create a new repository.

        Args:
            user_id: User identifier
            url: Repository clone URL
            name: Repository name (extracted from URL if not provided)
            default_branch: Default branch name
            override_token: Repository-specific token override
            github_source_id: If synced from a GitHub source
            github_metadata: Additional metadata from GitHub API

        Returns:
            Created Repository

        Raises:
            ValueError: If repository with same URL already exists
        """
        async with DbContext.get_session_async() as session:
            # Check if repository already exists for this user
            existing = await self._get_by_url(session, user_id, url)
            if existing:
                raise ValueError(f"Repository with URL '{url}' already exists")

            # Determine source type
            source_type = (
                RepositorySourceType.GITHUB_SYNC.value
                if github_source_id
                else RepositorySourceType.STANDALONE.value
            )

            # Extract name from URL if not provided
            repo_name = name or self.extract_name_from_url(url)
            full_name = self.build_full_name(url)

            # Encrypt token if provided
            encrypted_token = None
            if override_token:
                encrypted_token = token_encryption.encrypt(override_token)

            # Create repository
            repo = Repository(
                user_id=user_id,
                github_source_id=github_source_id,
                name=repo_name,
                full_name=full_name,
                url=url,
                default_branch=default_branch,
                source_type=source_type,
                is_manually_added=(source_type == RepositorySourceType.STANDALONE.value),
                override_token=encrypted_token,
            )

            # Apply GitHub metadata if provided
            if github_metadata:
                if 'github_id' in github_metadata:
                    repo.github_id = github_metadata['github_id']
                if 'html_url' in github_metadata:
                    repo.html_url = github_metadata['html_url']
                if 'description' in github_metadata:
                    repo.description = github_metadata['description']
                if 'is_private' in github_metadata:
                    repo.is_private = github_metadata['is_private']
                if 'is_fork' in github_metadata:
                    repo.is_fork = github_metadata['is_fork']
                if 'is_archived' in github_metadata:
                    repo.is_archived = github_metadata['is_archived']
                if 'language' in github_metadata:
                    repo.language = github_metadata['language']
                if 'stars_count' in github_metadata:
                    repo.stars_count = github_metadata['stars_count']
                if 'forks_count' in github_metadata:
                    repo.forks_count = github_metadata['forks_count']
                if 'default_branch' in github_metadata:
                    repo.default_branch = github_metadata['default_branch']

            session.add(repo)
            await session.commit()
            await session.refresh(repo)

            logger.info(f"Created repository {repo.id} for user {user_id}: {url}")
            return repo

    async def _get_by_url(self, session, user_id: str, url: str) -> Optional[Repository]:
        """Internal method to get repository by URL within a session.

        Matches against normalized URL variants (with/without .git suffix)
        so that 'repo' and 'repo.git' resolve to the same record.
        """
        variants = self.url_variants(url)
        query = select(Repository).where(
            and_(
                Repository.user_id == user_id,
                col(Repository.url).in_(variants),
                Repository.is_deleted == False
            )
        )
        result = await session.exec(query)
        return result.first()

    async def get_repository(
        self,
        user_id: str,
        repository_id: UUID,
    ) -> Optional[Repository]:
        """
        Get repository by ID.

        Args:
            user_id: User identifier
            repository_id: Repository UUID

        Returns:
            Repository or None if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(Repository).where(
                and_(
                    Repository.id == repository_id,
                    Repository.user_id == user_id,
                    Repository.is_deleted == False
                )
            )
            result = await session.exec(query)
            return result.one_or_none()

    async def get_repository_by_url(
        self,
        user_id: str,
        url: str,
    ) -> Optional[Repository]:
        """
        Get repository by URL.

        Args:
            user_id: User identifier
            url: Repository URL

        Returns:
            Repository or None if not found
        """
        async with DbContext.get_session_async() as session:
            return await self._get_by_url(session, user_id, url)

    async def list_repositories(
        self,
        user_id: str,
        source_type: Optional[str] = None,
        github_source_id: Optional[UUID] = None,
        search: Optional[str] = None,
        page: int = 1,
        limit: int = 20,
        include_deleted: bool = False,
    ) -> Tuple[List[Repository], int]:
        """
        List repositories with filters and pagination.

        Args:
            user_id: User identifier
            source_type: Filter by source type ('github_sync' | 'standalone')
            github_source_id: Filter by GitHub source
            search: Search in name/full_name
            page: Page number (1-indexed)
            limit: Items per page
            include_deleted: Whether to include deleted repos

        Returns:
            Tuple of (repositories, total_count)
        """
        async with DbContext.get_session_async() as session:
            # Base query
            base_conditions = [Repository.user_id == user_id]

            if not include_deleted:
                base_conditions.append(Repository.is_deleted == False)

            # Apply filters
            if source_type:
                base_conditions.append(Repository.source_type == source_type)

            if github_source_id:
                base_conditions.append(Repository.github_source_id == github_source_id)

            if search:
                safe_search = search.replace("%", "\\%").replace("_", "\\_")
                search_pattern = f"%{safe_search}%"
                base_conditions.append(
                    or_(
                        Repository.name.ilike(search_pattern),
                        Repository.full_name.ilike(search_pattern),
                        Repository.description.ilike(search_pattern),
                    )
                )

            # Count query
            count_query = select(func.count(Repository.id)).where(and_(*base_conditions))
            count_result = await session.exec(count_query)
            total = count_result.one()

            # Data query with pagination
            offset = (page - 1) * limit
            query = (
                select(Repository)
                .where(and_(*base_conditions))
                .order_by(desc(Repository.modified_on))
                .limit(limit)
                .offset(offset)
            )

            result = await session.exec(query)
            repositories = list(result.all())

            return repositories, total

    async def update_repository(
        self,
        user_id: str,
        repository_id: UUID,
        name: Optional[str] = None,
        default_branch: Optional[str] = None,
        override_token: Optional[str] = None,
    ) -> Repository:
        """
        Update repository.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            name: New name
            default_branch: New default branch
            override_token: New override token (empty string to clear)

        Returns:
            Updated Repository

        Raises:
            ValueError: If repository not found
        """
        async with DbContext.get_session_async() as session:
            query = select(Repository).where(
                and_(
                    Repository.id == repository_id,
                    Repository.user_id == user_id,
                    Repository.is_deleted == False
                )
            )
            result = await session.exec(query)
            repo = result.one_or_none()

            if not repo:
                raise ValueError(f"Repository {repository_id} not found")

            # Update fields
            if name is not None:
                repo.name = name

            if default_branch is not None:
                repo.default_branch = default_branch

            if override_token is not None:
                if override_token.strip():
                    repo.override_token = token_encryption.encrypt(override_token.strip())
                else:
                    repo.override_token = None

            repo.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)

            session.add(repo)
            await session.commit()
            await session.refresh(repo)

            logger.info(f"Updated repository {repository_id} for user {user_id}")
            return repo

    async def delete_repository(
        self,
        user_id: str,
        repository_id: UUID,
    ) -> bool:
        """
        Soft delete repository.

        Args:
            user_id: User identifier
            repository_id: Repository UUID

        Returns:
            True if deleted, False if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(Repository).where(
                and_(
                    Repository.id == repository_id,
                    Repository.user_id == user_id,
                    Repository.is_deleted == False
                )
            )
            result = await session.exec(query)
            repo = result.one_or_none()

            if not repo:
                return False

            repo.is_deleted = True
            repo.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)

            session.add(repo)
            await session.commit()

            logger.info(f"Deleted repository {repository_id} for user {user_id}")
            return True

    async def resolve_github_token(
        self,
        user_id: str,
        repository_id: UUID,
        provided_token: Optional[str] = None,
        workspace_id: Optional[UUID] = None,
    ) -> Tuple[Optional[str], Optional[TokenSource]]:
        """
        Resolve GitHub token using inheritance chain.

        Priority order:
        1. Provided token (if passed)
        2. Repository override token
        3. GitHub source override token (if synced from a source)
        4. Workspace override token (if workspace_id provided, or first workspace with token)
        5. Global user token

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            provided_token: Token provided directly
            workspace_id: Optional workspace context for token resolution

        Returns:
            Tuple of (token, source). Token is decrypted.
        """
        # 1. Provided token has highest priority
        if provided_token:
            return provided_token, TokenSource.PROVIDED

        async with DbContext.get_session_async() as session:
            # Get repository
            repo_query = select(Repository).where(
                and_(
                    Repository.id == repository_id,
                    Repository.user_id == user_id,
                    Repository.is_deleted == False
                )
            )
            repo_result = await session.exec(repo_query)
            repo = repo_result.one_or_none()

            if not repo:
                raise ValueError(f"Repository {repository_id} not found")

            # 2. Repository override token
            if repo.override_token:
                return token_encryption.decrypt(repo.override_token), TokenSource.REPOSITORY

            # 3. GitHub source override token (if synced from a source)
            if repo.github_source_id:
                source_query = select(GitHubSource).where(
                    and_(
                        GitHubSource.id == repo.github_source_id,
                        GitHubSource.user_id == user_id,
                        GitHubSource.is_deleted == False
                    )
                )
                source_result = await session.exec(source_query)
                source = source_result.one_or_none()

                if source and source.override_token:
                    return token_encryption.decrypt(source.override_token), TokenSource.GITHUB_SOURCE

            # 4. Workspace override token
            if workspace_id:
                # Use the specific workspace if provided
                workspace_query = select(Workspace).where(
                    and_(
                        Workspace.id == workspace_id,
                        Workspace.user_id == user_id,
                        Workspace.is_deleted == False
                    )
                )
                workspace_result = await session.exec(workspace_query)
                workspace = workspace_result.one_or_none()

                if workspace and workspace.override_token:
                    return token_encryption.decrypt(workspace.override_token), TokenSource.WORKSPACE
            else:
                # Find any workspace containing this repo that has a token
                wr_query = (
                    select(Workspace)
                    .join(WorkspaceRepository, WorkspaceRepository.workspace_id == Workspace.id)
                    .where(
                        and_(
                            WorkspaceRepository.repository_id == repository_id,
                            WorkspaceRepository.is_deleted == False,
                            Workspace.user_id == user_id,
                            Workspace.is_deleted == False,
                            Workspace.override_token.isnot(None),
                        )
                    )
                    .order_by(Workspace.created_on)  # Use oldest workspace with token
                    .limit(1)
                )
                wr_result = await session.exec(wr_query)
                workspace = wr_result.one_or_none()

                if workspace and workspace.override_token:
                    return token_encryption.decrypt(workspace.override_token), TokenSource.WORKSPACE

            # 5. Global user token
            settings_query = select(UserSettings).where(
                and_(
                    UserSettings.user_id == user_id,
                    UserSettings.is_deleted == False
                )
            )
            settings_result = await session.exec(settings_query)
            settings = settings_result.one_or_none()

            if settings and settings.global_github_token:
                return token_encryption.decrypt(settings.global_github_token), TokenSource.GLOBAL

            return None, None

    async def fetch_branches(
        self,
        user_id: str,
        repository_id: UUID,
        provided_token: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Fetch branches from GitHub API.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            provided_token: Optional token to use

        Returns:
            List of branch info dicts

        Raises:
            ValueError: If repository not found or no token available
        """
        # Get repository
        repo = await self.get_repository(user_id, repository_id)
        if not repo:
            raise ValueError(f"Repository {repository_id} not found")

        # Resolve token
        token, _ = await self.resolve_github_token(user_id, repository_id, provided_token)
        if not token:
            raise ValueError("No GitHub token available for this repository")

        # Extract owner and repo from URL
        owner = self.extract_owner_from_url(repo.url)
        repo_name = self.extract_name_from_url(repo.url)

        if not owner:
            raise ValueError(f"Could not extract owner from URL: {repo.url}")

        # Fetch branches from GitHub
        from .github_api_client import GitHubAPIClient

        async with GitHubAPIClient(token) as client:
            branches = await client.list_branches(owner, repo_name)

        # Format response
        return [
            GitHubAPIClient.extract_branch_info(b, repo.default_branch)
            for b in branches
        ]

    async def get_or_create_by_url(
        self,
        user_id: str,
        url: str,
        name: Optional[str] = None,
        default_branch: str = "main",
    ) -> Tuple[Repository, bool]:
        """
        Get existing repository or create new one.

        Args:
            user_id: User identifier
            url: Repository URL
            name: Repository name
            default_branch: Default branch

        Returns:
            Tuple of (Repository, created: bool)
        """
        existing = await self.get_repository_by_url(user_id, url)
        if existing:
            return existing, False

        repo = await self.create_repository(
            user_id=user_id,
            url=url,
            name=name,
            default_branch=default_branch,
        )
        return repo, True

    async def get_repository_by_github_id(
        self,
        user_id: str,
        github_id: int,
    ) -> Optional[Repository]:
        """
        Get repository by GitHub's numeric ID.

        Useful for synced repositories.

        Args:
            user_id: User identifier
            github_id: GitHub's numeric repository ID

        Returns:
            Repository or None if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(Repository).where(
                and_(
                    Repository.user_id == user_id,
                    Repository.github_id == github_id,
                    Repository.is_deleted == False
                )
            )
            result = await session.exec(query)
            return result.one_or_none()

    async def update_from_github(
        self,
        user_id: str,
        repository_id: UUID,
        github_metadata: Dict[str, Any],
    ) -> Repository:
        """
        Update repository with fresh metadata from GitHub.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            github_metadata: Metadata from GitHub API

        Returns:
            Updated Repository

        Raises:
            ValueError: If repository not found
        """
        async with DbContext.get_session_async() as session:
            query = select(Repository).where(
                and_(
                    Repository.id == repository_id,
                    Repository.user_id == user_id,
                    Repository.is_deleted == False
                )
            )
            result = await session.exec(query)
            repo = result.one_or_none()

            if not repo:
                raise ValueError(f"Repository {repository_id} not found")

            now = datetime.now(timezone.utc).replace(tzinfo=None)

            # Update metadata fields
            if 'name' in github_metadata:
                repo.name = github_metadata['name']
            if 'full_name' in github_metadata:
                repo.full_name = github_metadata['full_name']
            if 'url' in github_metadata:
                repo.url = github_metadata['url']
            if 'html_url' in github_metadata:
                repo.html_url = github_metadata['html_url']
            if 'description' in github_metadata:
                repo.description = github_metadata['description']
            if 'default_branch' in github_metadata:
                repo.default_branch = github_metadata['default_branch']
            if 'is_private' in github_metadata:
                repo.is_private = github_metadata['is_private']
            if 'is_fork' in github_metadata:
                repo.is_fork = github_metadata['is_fork']
            if 'is_archived' in github_metadata:
                repo.is_archived = github_metadata['is_archived']
            if 'language' in github_metadata:
                repo.language = github_metadata['language']
            if 'stars_count' in github_metadata:
                repo.stars_count = github_metadata['stars_count']
            if 'forks_count' in github_metadata:
                repo.forks_count = github_metadata['forks_count']
            if 'github_updated_at' in github_metadata:
                repo.github_updated_at = github_metadata['github_updated_at']
            if 'github_pushed_at' in github_metadata:
                repo.github_pushed_at = github_metadata['github_pushed_at']

            repo.last_synced_at = now
            repo.modified_on = now

            session.add(repo)
            await session.commit()
            await session.refresh(repo)

            logger.info(f"Updated repository {repository_id} from GitHub metadata")
            return repo

    async def refresh_repository_metadata(
        self,
        user_id: str,
        repository_id: UUID,
        provided_token: Optional[str] = None,
    ) -> Repository:
        """
        Refresh repository metadata by fetching from GitHub API.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            provided_token: Optional token to use

        Returns:
            Updated Repository

        Raises:
            ValueError: If repository not found or no token available
        """
        # Get repository
        repo = await self.get_repository(user_id, repository_id)
        if not repo:
            raise ValueError(f"Repository {repository_id} not found")

        # Resolve token
        token, _ = await self.resolve_github_token(user_id, repository_id, provided_token)
        if not token:
            raise ValueError("No GitHub token available for this repository")

        # Extract owner and repo from URL
        owner = self.extract_owner_from_url(repo.url)
        repo_name = self.extract_name_from_url(repo.url)

        if not owner:
            raise ValueError(f"Could not extract owner from URL: {repo.url}")

        # Fetch from GitHub
        from .github_api_client import GitHubAPIClient

        async with GitHubAPIClient(token) as client:
            repo_data = await client.get_repository(owner, repo_name)

        # Extract and update metadata
        metadata = GitHubAPIClient.extract_repo_metadata(repo_data)
        return await self.update_from_github(user_id, repository_id, metadata)

    async def list_repositories_by_source(
        self,
        user_id: str,
        github_source_id: UUID,
        include_deleted: bool = False,
    ) -> List[Repository]:
        """
        List all repositories for a specific GitHub source.

        Args:
            user_id: User identifier
            github_source_id: GitHub source UUID
            include_deleted: Include soft-deleted repositories

        Returns:
            List of repositories
        """
        async with DbContext.get_session_async() as session:
            conditions = [
                Repository.user_id == user_id,
                Repository.github_source_id == github_source_id,
            ]

            if not include_deleted:
                conditions.append(Repository.is_deleted == False)

            query = (
                select(Repository)
                .where(and_(*conditions))
                .order_by(desc(Repository.modified_on))
            )

            result = await session.exec(query)
            return list(result.all())

    async def count_repositories_by_source(
        self,
        user_id: str,
        github_source_id: UUID,
    ) -> int:
        """
        Count repositories for a specific GitHub source.

        Args:
            user_id: User identifier
            github_source_id: GitHub source UUID

        Returns:
            Repository count
        """
        async with DbContext.get_session_async() as session:
            query = select(func.count(Repository.id)).where(
                and_(
                    Repository.user_id == user_id,
                    Repository.github_source_id == github_source_id,
                    Repository.is_deleted == False
                )
            )
            result = await session.exec(query)
            return result.one()

    async def get_workspaces_for_repository(
        self,
        user_id: str,
        repository_id: UUID,
    ) -> List[Workspace]:
        """
        Get all workspaces containing a repository.

        Args:
            user_id: User identifier
            repository_id: Repository UUID

        Returns:
            List of workspaces containing the repository
        """
        async with DbContext.get_session_async() as session:
            query = (
                select(Workspace)
                .join(WorkspaceRepository, WorkspaceRepository.workspace_id == Workspace.id)
                .where(
                    and_(
                        WorkspaceRepository.repository_id == repository_id,
                        WorkspaceRepository.is_deleted == False,
                        Workspace.user_id == user_id,
                        Workspace.is_deleted == False,
                    )
                )
                .order_by(Workspace.name)
            )

            result = await session.exec(query)
            return list(result.all())

    async def list_indexing_tasks(
        self,
        user_id: str,
        repository_id: UUID,
        status: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[IndexingTask], int]:
        """
        List indexing tasks for a repository.

        Convenience method that wraps IndexingTaskService.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            status: Optional status filter
            limit: Maximum tasks to return
            offset: Pagination offset

        Returns:
            Tuple of (tasks list, total count)
        """
        from . import indexing_task_service
        return await indexing_task_service.list_tasks_by_repository(
            user_id=user_id,
            repository_id=repository_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def get_latest_indexing_task(
        self,
        user_id: str,
        repository_id: UUID,
        branch_name: Optional[str] = None,
    ) -> Optional[IndexingTask]:
        """
        Get the latest indexing task for a repository.

        Convenience method that wraps IndexingTaskService.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            branch_name: Optional branch filter

        Returns:
            Most recent task or None
        """
        from . import indexing_task_service
        return await indexing_task_service.get_latest_task_for_repository(
            user_id=user_id,
            repository_id=repository_id,
            branch_name=branch_name,
        )
