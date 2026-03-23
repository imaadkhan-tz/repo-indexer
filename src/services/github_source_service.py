"""
GitHub Source Service - manages GitHub organizations and user accounts.
"""
import logging
from datetime import datetime, timezone
from typing import List, Optional, Tuple, Dict, Any
from uuid import UUID

from sqlmodel import select, and_, func, desc

from ..db.context import DbContext
from ..entities import (
    GitHubSource,
    GitHubSourceType,
    GitHubSourceSyncStatus,
    Repository,
    RepositorySourceType,
    UserSettings,
)
from ..utils.encryption import token_encryption
from .github_api_client import GitHubAPIClient, GitHubAPIError

logger = logging.getLogger(__name__)


class GitHubSourceService:
    """
    Service for managing GitHub sources (organizations and user accounts).

    Handles:
    - Discovering available sources from GitHub
    - Adding sources to user accounts
    - Syncing repositories from sources
    - CRUD operations for sources
    """

    async def discover_sources(
        self,
        github_token: str,
    ) -> Dict[str, Any]:
        """
        Discover available GitHub sources using the provided token.

        Returns the authenticated user and their organizations.

        Args:
            github_token: GitHub Personal Access Token

        Returns:
            Dict with 'user' and 'organizations' keys

        Raises:
            GitHubAPIError: If token is invalid or API fails
        """
        async with GitHubAPIClient(github_token) as client:
            # Get authenticated user
            user_data = await client.get_authenticated_user()

            # Get organizations
            orgs_data = await client.list_user_organizations()

            # Format user as potential source
            user_source = {
                "source_type": GitHubSourceType.USER.value,
                "github_id": user_data.get("id"),
                "login": user_data.get("login"),
                "name": user_data.get("name") or user_data.get("login"),
                "avatar_url": user_data.get("avatar_url"),
                "html_url": user_data.get("html_url"),
                "description": user_data.get("bio"),
                "public_repos": user_data.get("public_repos", 0),
                "total_private_repos": user_data.get("total_private_repos", 0),
            }

            # Format organizations as potential sources
            org_sources = []
            for org in orgs_data:
                org_sources.append({
                    "source_type": GitHubSourceType.ORGANIZATION.value,
                    "github_id": org.get("id"),
                    "login": org.get("login"),
                    "name": org.get("login"),  # Org name needs separate API call
                    "avatar_url": org.get("avatar_url"),
                    "html_url": f"https://github.com/{org.get('login')}",
                    "description": org.get("description"),
                })

            return {
                "user": user_source,
                "organizations": org_sources,
            }

    async def add_source(
        self,
        user_id: str,
        source_type: GitHubSourceType,
        github_id: int,
        login: str,
        name: Optional[str] = None,
        avatar_url: Optional[str] = None,
        html_url: Optional[str] = None,
        description: Optional[str] = None,
        override_token: Optional[str] = None,
    ) -> GitHubSource:
        """
        Add a GitHub source for a user.

        Args:
            user_id: User identifier
            source_type: Type of source (organization or user)
            github_id: GitHub's numeric ID for the source
            login: GitHub login/username
            name: Display name
            avatar_url: Avatar URL
            html_url: Web URL
            description: Description
            override_token: Optional override token for this source

        Returns:
            Created GitHubSource

        Raises:
            ValueError: If source already exists for this user
        """
        async with DbContext.get_session_async() as session:
            # Check if source already exists (including soft-deleted)
            existing = await self._get_by_github_id(session, user_id, github_id, include_deleted=True)
            
            if existing:
                if existing.is_deleted:
                    # REACTIVATE: Restore soft-deleted source
                    now = datetime.now(timezone.utc).replace(tzinfo=None)
                    
                    existing.is_deleted = False
                    existing.is_active = True
                    existing.source_type = source_type.value
                    existing.login = login
                    existing.name = name or login
                    existing.avatar_url = avatar_url
                    existing.html_url = html_url
                    existing.description = description
                    existing.sync_status = GitHubSourceSyncStatus.PENDING.value
                    existing.sync_error = None
                    existing.last_synced_at = None
                    existing.modified_on = now
                    
                    if override_token:
                        existing.override_token = token_encryption.encrypt(override_token)
                    
                    session.add(existing)
                    
                    # Optionally reactivate associated repositories that were soft-deleted
                    repo_query = select(Repository).where(
                        and_(
                            Repository.github_source_id == existing.id,
                            Repository.user_id == user_id,
                            Repository.is_deleted == True
                        )
                    )
                    repo_result = await session.exec(repo_query)
                    reactivated_repos = repo_result.all()
                    
                    for repo in reactivated_repos:
                        repo.is_deleted = False
                        repo.is_active = True
                        repo.modified_on = now
                        session.add(repo)
                    
                    await session.commit()
                    await session.refresh(existing)
                    
                    logger.info(
                        f"Reactivated GitHub source {existing.id} ({login}) for user {user_id} "
                        f"(with {len(list(reactivated_repos))} repositories)"
                    )
                    return existing
                else:
                    raise ValueError(f"GitHub source '{login}' already exists for this user")

            # Create new source
            encrypted_token = None
            if override_token:
                encrypted_token = token_encryption.encrypt(override_token)

            source = GitHubSource(
                user_id=user_id,
                source_type=source_type.value,
                github_id=github_id,
                login=login,
                name=name or login,
                avatar_url=avatar_url,
                html_url=html_url,
                description=description,
                override_token=encrypted_token,
                sync_status=GitHubSourceSyncStatus.PENDING.value,
            )

            session.add(source)
            await session.commit()
            await session.refresh(source)

            logger.info(f"Created GitHub source {source.id} ({login}) for user {user_id}")
            return source

    async def _get_by_github_id(
        self,
        session,
        user_id: str,
        github_id: int,
        include_deleted: bool = False,
    ) -> Optional[GitHubSource]:
        """Internal method to get source by GitHub ID.
        
        Args:
            session: Database session
            user_id: User identifier
            github_id: GitHub's numeric ID
            include_deleted: If True, includes soft-deleted sources
        """
        conditions = [
            GitHubSource.user_id == user_id,
            GitHubSource.github_id == github_id,
        ]
        
        if not include_deleted:
            conditions.append(GitHubSource.is_deleted == False)
        
        query = select(GitHubSource).where(and_(*conditions))
        result = await session.exec(query)
        return result.one_or_none()

    async def get_source(
        self,
        user_id: str,
        source_id: UUID,
    ) -> Optional[GitHubSource]:
        """
        Get a GitHub source by ID.

        Args:
            user_id: User identifier
            source_id: Source UUID

        Returns:
            GitHubSource or None if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(GitHubSource).where(
                and_(
                    GitHubSource.id == source_id,
                    GitHubSource.user_id == user_id,
                    GitHubSource.is_deleted == False
                )
            )
            result = await session.exec(query)
            return result.one_or_none()

    async def list_sources(
        self,
        user_id: str,
        source_type: Optional[GitHubSourceType] = None,
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[GitHubSource], int]:
        """
        List GitHub sources for a user.

        Args:
            user_id: User identifier
            source_type: Filter by source type
            page: Page number (1-indexed)
            limit: Items per page

        Returns:
            Tuple of (sources, total_count)
        """
        async with DbContext.get_session_async() as session:
            # Base conditions
            conditions = [
                GitHubSource.user_id == user_id,
                GitHubSource.is_deleted == False
            ]

            if source_type:
                conditions.append(GitHubSource.source_type == source_type.value)

            # Count query
            count_query = select(func.count(GitHubSource.id)).where(and_(*conditions))
            count_result = await session.exec(count_query)
            total = count_result.one()

            # Data query with pagination
            offset = (page - 1) * limit
            query = (
                select(GitHubSource)
                .where(and_(*conditions))
                .order_by(desc(GitHubSource.created_on))
                .limit(limit)
                .offset(offset)
            )

            result = await session.exec(query)
            sources = list(result.all())

            return sources, total

    async def update_source(
        self,
        user_id: str,
        source_id: UUID,
        name: Optional[str] = None,
        override_token: Optional[str] = None,
    ) -> GitHubSource:
        """
        Update a GitHub source.

        Args:
            user_id: User identifier
            source_id: Source UUID
            name: New display name
            override_token: New override token (empty string to clear)

        Returns:
            Updated GitHubSource

        Raises:
            ValueError: If source not found
        """
        async with DbContext.get_session_async() as session:
            query = select(GitHubSource).where(
                and_(
                    GitHubSource.id == source_id,
                    GitHubSource.user_id == user_id,
                    GitHubSource.is_deleted == False
                )
            )
            result = await session.exec(query)
            source = result.one_or_none()

            if not source:
                raise ValueError(f"GitHub source {source_id} not found")

            # Update fields
            if name is not None:
                source.name = name

            if override_token is not None:
                if override_token.strip():
                    source.override_token = token_encryption.encrypt(override_token.strip())
                else:
                    source.override_token = None

            source.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)

            session.add(source)
            await session.commit()
            await session.refresh(source)

            logger.info(f"Updated GitHub source {source_id} for user {user_id}")
            return source

    async def delete_source(
        self,
        user_id: str,
        source_id: UUID,
        delete_repositories: bool = False,
    ) -> bool:
        """
        Soft delete a GitHub source.

        Args:
            user_id: User identifier
            source_id: Source UUID
            delete_repositories: Also delete associated repositories

        Returns:
            True if deleted, False if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(GitHubSource).where(
                and_(
                    GitHubSource.id == source_id,
                    GitHubSource.user_id == user_id,
                    GitHubSource.is_deleted == False
                )
            )
            result = await session.exec(query)
            source = result.one_or_none()

            if not source:
                return False

            now = datetime.now(timezone.utc).replace(tzinfo=None)

            # Optionally delete associated repositories
            if delete_repositories:
                repo_query = select(Repository).where(
                    and_(
                        Repository.github_source_id == source_id,
                        Repository.user_id == user_id,
                        Repository.is_deleted == False
                    )
                )
                repo_result = await session.exec(repo_query)
                repositories = repo_result.all()

                for repo in repositories:
                    repo.is_deleted = True
                    repo.modified_on = now
                    session.add(repo)

                logger.info(f"Deleted {len(list(repositories))} repositories for source {source_id}")

            source.is_deleted = True
            source.modified_on = now

            session.add(source)
            await session.commit()

            logger.info(f"Deleted GitHub source {source_id} for user {user_id}")
            return True

    async def sync_repositories(
        self,
        user_id: str,
        source_id: UUID,
        github_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Sync repositories from a GitHub source.

        Fetches all repositories from the source (org or user account)
        and creates/updates Repository records.

        Args:
            user_id: User identifier
            source_id: Source UUID
            github_token: Optional token to use (otherwise resolved)

        Returns:
            Sync result with counts: created, updated, deleted, total

        Raises:
            ValueError: If source not found or no token available
        """
        # Get source
        source = await self.get_source(user_id, source_id)
        if not source:
            raise ValueError(f"GitHub source {source_id} not found")

        # Resolve token
        token = await self._resolve_token_for_source(user_id, source, github_token)
        if not token:
            raise ValueError("No GitHub token available for this source")

        # Update sync status
        await self._update_sync_status(source_id, GitHubSourceSyncStatus.SYNCING)

        try:
            # Fetch repositories from GitHub
            async with GitHubAPIClient(token) as client:
                if source.source_type_enum == GitHubSourceType.ORGANIZATION:
                    repos_data = await client.list_organization_repositories(source.login)
                else:
                    repos_data = await client.list_user_repositories(source.login)

            # Sync repositories to database
            result = await self._sync_repos_to_db(
                user_id=user_id,
                source=source,
                repos_data=repos_data,
            )

            # Update source with success status
            await self._update_sync_success(source_id, result["total"])

            logger.info(
                f"Synced repositories for source {source_id}: "
                f"created={result['created']}, updated={result['updated']}, "
                f"removed={result['removed']}, total={result['total']}"
            )

            return result

        except Exception as e:
            # Update source with error status
            await self._update_sync_error(source_id, str(e))
            raise

    async def _resolve_token_for_source(
        self,
        user_id: str,
        source: GitHubSource,
        provided_token: Optional[str] = None,
    ) -> Optional[str]:
        """
        Resolve GitHub token for a source.

        Priority:
        1. Provided token
        2. Source override token
        3. Global user token
        """
        # 1. Provided token
        if provided_token:
            return provided_token

        # 2. Source override token
        if source.override_token:
            return token_encryption.decrypt(source.override_token)

        # 3. Global user token
        async with DbContext.get_session_async() as session:
            query = select(UserSettings).where(
                and_(
                    UserSettings.user_id == user_id,
                    UserSettings.is_deleted == False
                )
            )
            result = await session.exec(query)
            settings = result.one_or_none()

            if settings and settings.global_github_token:
                return token_encryption.decrypt(settings.global_github_token)

        return None

    async def _sync_repos_to_db(
        self,
        user_id: str,
        source: GitHubSource,
        repos_data: List[Dict[str, Any]],
    ) -> Dict[str, int]:
        """
        Sync repository data to database.

        Creates new repos, updates existing ones, and marks missing ones.
        """
        created = 0
        updated = 0
        removed = 0

        async with DbContext.get_session_async() as session:
            # Get existing repos for this source (including soft-deleted, so we can re-activate them)
            existing_query = select(Repository).where(
                and_(
                    Repository.github_source_id == source.id,
                    Repository.user_id == user_id,
                )
            )
            existing_result = await session.exec(existing_query)
            existing_repos = {r.github_id: r for r in existing_result.all()}

            # Also index all user repos by URL to catch cross-source duplicates
            all_user_repos_query = select(Repository).where(
                Repository.user_id == user_id,
            )
            all_user_repos_result = await session.exec(all_user_repos_query)
            existing_by_url = {r.url: r for r in all_user_repos_result.all()}

            # Track which repos we see from GitHub
            seen_github_ids = set()
            now = datetime.now(timezone.utc).replace(tzinfo=None)

            for repo_data in repos_data:
                github_id = repo_data.get("id")
                seen_github_ids.add(github_id)

                metadata = GitHubAPIClient.extract_repo_metadata(repo_data)

                if github_id in existing_repos:
                    # Update existing repo (re-activate if soft-deleted)
                    repo = existing_repos[github_id]
                    self._update_repo_from_metadata(repo, metadata)
                    repo.is_deleted = False
                    repo.last_synced_at = now
                    repo.modified_on = now
                    session.add(repo)
                    updated += 1
                elif metadata["url"] in existing_by_url:
                    # Repo exists under a different source or was soft-deleted — adopt it
                    repo = existing_by_url[metadata["url"]]
                    self._update_repo_from_metadata(repo, metadata)
                    repo.github_source_id = source.id
                    repo.github_id = github_id
                    repo.is_deleted = False
                    repo.source_type = RepositorySourceType.GITHUB_SYNC.value
                    repo.last_synced_at = now
                    repo.modified_on = now
                    session.add(repo)
                    updated += 1
                else:
                    # Truly new repo
                    repo = Repository(
                        user_id=user_id,
                        github_source_id=source.id,
                        github_id=github_id,
                        name=metadata["name"],
                        full_name=metadata["full_name"],
                        url=metadata["url"],
                        html_url=metadata.get("html_url"),
                        description=metadata.get("description"),
                        default_branch=metadata.get("default_branch", "main"),
                        is_private=metadata.get("is_private", False),
                        is_fork=metadata.get("is_fork", False),
                        is_archived=metadata.get("is_archived", False),
                        language=metadata.get("language"),
                        stars_count=metadata.get("stars_count", 0),
                        forks_count=metadata.get("forks_count", 0),
                        source_type=RepositorySourceType.GITHUB_SYNC.value,
                        is_manually_added=False,
                        last_synced_at=now,
                    )
                    session.add(repo)
                    created += 1

            # Mark repos that no longer exist on GitHub
            for github_id, repo in existing_repos.items():
                if github_id not in seen_github_ids and not repo.is_deleted:
                    repo.is_deleted = True
                    repo.modified_on = now
                    session.add(repo)
                    removed += 1

            await session.commit()

        return {
            "created": created,
            "updated": updated,
            "removed": removed,
            "total": len(repos_data),
        }

    def _update_repo_from_metadata(
        self,
        repo: Repository,
        metadata: Dict[str, Any],
    ) -> None:
        """Update repository fields from GitHub metadata."""
        if metadata.get("name"):
            repo.name = metadata["name"]
        if metadata.get("full_name"):
            repo.full_name = metadata["full_name"]
        if metadata.get("url"):
            repo.url = metadata["url"]
        if metadata.get("html_url"):
            repo.html_url = metadata["html_url"]
        if "description" in metadata:
            repo.description = metadata["description"]
        if metadata.get("default_branch"):
            repo.default_branch = metadata["default_branch"]
        if "is_private" in metadata:
            repo.is_private = metadata["is_private"]
        if "is_fork" in metadata:
            repo.is_fork = metadata["is_fork"]
        if "is_archived" in metadata:
            repo.is_archived = metadata["is_archived"]
        if "language" in metadata:
            repo.language = metadata["language"]
        if "stars_count" in metadata:
            repo.stars_count = metadata["stars_count"]
        if "forks_count" in metadata:
            repo.forks_count = metadata["forks_count"]

    async def _update_sync_status(
        self,
        source_id: UUID,
        status: GitHubSourceSyncStatus,
    ) -> None:
        """Update source sync status."""
        async with DbContext.get_session_async() as session:
            query = select(GitHubSource).where(GitHubSource.id == source_id)
            result = await session.exec(query)
            source = result.one_or_none()

            if source:
                source.sync_status = status.value
                source.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)
                session.add(source)
                await session.commit()

    async def _update_sync_success(
        self,
        source_id: UUID,
        repo_count: int,
    ) -> None:
        """Update source after successful sync."""
        async with DbContext.get_session_async() as session:
            query = select(GitHubSource).where(GitHubSource.id == source_id)
            result = await session.exec(query)
            source = result.one_or_none()

            if source:
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                source.sync_status = GitHubSourceSyncStatus.COMPLETED.value
                source.last_synced_at = now
                source.sync_error = None
                source.repo_count = repo_count
                source.modified_on = now
                session.add(source)
                await session.commit()

    async def _update_sync_error(
        self,
        source_id: UUID,
        error: str,
    ) -> None:
        """Update source after sync error."""
        async with DbContext.get_session_async() as session:
            query = select(GitHubSource).where(GitHubSource.id == source_id)
            result = await session.exec(query)
            source = result.one_or_none()

            if source:
                source.sync_status = GitHubSourceSyncStatus.FAILED.value
                source.sync_error = error[:500] if error else None  # Truncate long errors
                source.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)
                session.add(source)
                await session.commit()

    async def get_source_token(
        self,
        user_id: str,
        source_id: UUID,
    ) -> Optional[str]:
        """
        Get the decrypted override token for a source.

        Used by token resolution chain.

        Args:
            user_id: User identifier
            source_id: Source UUID

        Returns:
            Decrypted token or None
        """
        source = await self.get_source(user_id, source_id)
        if source and source.override_token:
            return token_encryption.decrypt(source.override_token)
        return None
