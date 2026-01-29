"""
Workspace Service - manages user-defined repository groupings.
"""
import logging
from datetime import datetime, timezone
from typing import List, Optional, Tuple
from uuid import UUID

from sqlmodel import select, and_, func, desc

from ..db.context import DbContext
from ..entities import (
    Workspace,
    WorkspaceRepository,
    Repository,
)
from ..utils.encryption import token_encryption

logger = logging.getLogger(__name__)


class WorkspaceService:
    """
    Service for managing workspaces.

    Handles:
    - CRUD operations for workspaces
    - Adding/removing repositories from workspaces
    - Listing workspace-repository relationships
    """

    async def create_workspace(
        self,
        user_id: str,
        name: str,
        description: Optional[str] = None,
        color: Optional[str] = None,
        override_token: Optional[str] = None,
    ) -> Workspace:
        """
        Create a new workspace.

        Args:
            user_id: User identifier
            name: Workspace name
            description: Optional description
            color: Optional hex color for UI
            override_token: Optional override token

        Returns:
            Created Workspace

        Raises:
            ValueError: If workspace with same name exists for user
        """
        async with DbContext.get_session_async() as session:
            # Check if workspace with same name exists
            existing = await self._get_by_name(session, user_id, name)
            if existing:
                raise ValueError(f"Workspace '{name}' already exists")

            # Encrypt token if provided
            encrypted_token = None
            if override_token:
                encrypted_token = token_encryption.encrypt(override_token)

            # Create workspace
            workspace = Workspace(
                user_id=user_id,
                name=name,
                description=description,
                color=color,
                override_token=encrypted_token,
            )

            session.add(workspace)
            await session.commit()
            await session.refresh(workspace)

            logger.info(f"Created workspace {workspace.id} ({name}) for user {user_id}")
            return workspace

    async def _get_by_name(
        self,
        session,
        user_id: str,
        name: str,
    ) -> Optional[Workspace]:
        """Internal method to get workspace by name."""
        query = select(Workspace).where(
            and_(
                Workspace.user_id == user_id,
                Workspace.name == name,
                Workspace.is_deleted == False
            )
        )
        result = await session.execute(query)
        return result.scalar_one_or_none()

    async def get_workspace(
        self,
        user_id: str,
        workspace_id: UUID,
    ) -> Optional[Workspace]:
        """
        Get a workspace by ID.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID

        Returns:
            Workspace or None if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(Workspace).where(
                and_(
                    Workspace.id == workspace_id,
                    Workspace.user_id == user_id,
                    Workspace.is_deleted == False
                )
            )
            result = await session.execute(query)
            return result.scalar_one_or_none()

    async def list_workspaces(
        self,
        user_id: str,
        search: Optional[str] = None,
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Workspace], int]:
        """
        List workspaces for a user.

        Args:
            user_id: User identifier
            search: Optional search in name/description
            page: Page number (1-indexed)
            limit: Items per page

        Returns:
            Tuple of (workspaces, total_count)
        """
        async with DbContext.get_session_async() as session:
            # Base conditions
            conditions = [
                Workspace.user_id == user_id,
                Workspace.is_deleted == False
            ]

            if search:
                search_pattern = f"%{search}%"
                from sqlmodel import or_
                conditions.append(
                    or_(
                        Workspace.name.ilike(search_pattern),
                        Workspace.description.ilike(search_pattern),
                    )
                )

            # Count query
            count_query = select(func.count(Workspace.id)).where(and_(*conditions))
            count_result = await session.execute(count_query)
            total = count_result.scalar_one()

            # Data query with pagination
            offset = (page - 1) * limit
            query = (
                select(Workspace)
                .where(and_(*conditions))
                .order_by(desc(Workspace.created_on))
                .limit(limit)
                .offset(offset)
            )

            result = await session.execute(query)
            workspaces = list(result.scalars().all())

            return workspaces, total

    async def update_workspace(
        self,
        user_id: str,
        workspace_id: UUID,
        name: Optional[str] = None,
        description: Optional[str] = None,
        color: Optional[str] = None,
        override_token: Optional[str] = None,
    ) -> Workspace:
        """
        Update a workspace.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID
            name: New name
            description: New description
            color: New color
            override_token: New override token (empty string to clear)

        Returns:
            Updated Workspace

        Raises:
            ValueError: If workspace not found or name conflicts
        """
        async with DbContext.get_session_async() as session:
            query = select(Workspace).where(
                and_(
                    Workspace.id == workspace_id,
                    Workspace.user_id == user_id,
                    Workspace.is_deleted == False
                )
            )
            result = await session.execute(query)
            workspace = result.scalar_one_or_none()

            if not workspace:
                raise ValueError(f"Workspace {workspace_id} not found")

            # Check for name conflict if changing name
            if name is not None and name != workspace.name:
                existing = await self._get_by_name(session, user_id, name)
                if existing:
                    raise ValueError(f"Workspace '{name}' already exists")
                workspace.name = name

            # Update other fields
            if description is not None:
                workspace.description = description

            if color is not None:
                workspace.color = color

            if override_token is not None:
                if override_token.strip():
                    workspace.override_token = token_encryption.encrypt(override_token.strip())
                else:
                    workspace.override_token = None

            workspace.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)

            session.add(workspace)
            await session.commit()
            await session.refresh(workspace)

            logger.info(f"Updated workspace {workspace_id} for user {user_id}")
            return workspace

    async def delete_workspace(
        self,
        user_id: str,
        workspace_id: UUID,
    ) -> bool:
        """
        Soft delete a workspace.

        Note: Does not delete repositories, only the workspace membership.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID

        Returns:
            True if deleted, False if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(Workspace).where(
                and_(
                    Workspace.id == workspace_id,
                    Workspace.user_id == user_id,
                    Workspace.is_deleted == False
                )
            )
            result = await session.execute(query)
            workspace = result.scalar_one_or_none()

            if not workspace:
                return False

            now = datetime.now(timezone.utc).replace(tzinfo=None)

            # Soft delete workspace-repository relationships
            wr_query = select(WorkspaceRepository).where(
                and_(
                    WorkspaceRepository.workspace_id == workspace_id,
                    WorkspaceRepository.is_deleted == False
                )
            )
            wr_result = await session.execute(wr_query)
            for wr in wr_result.scalars().all():
                wr.is_deleted = True
                wr.modified_on = now
                session.add(wr)

            workspace.is_deleted = True
            workspace.modified_on = now

            session.add(workspace)
            await session.commit()

            logger.info(f"Deleted workspace {workspace_id} for user {user_id}")
            return True

    async def add_repository_to_workspace(
        self,
        user_id: str,
        workspace_id: UUID,
        repository_id: UUID,
    ) -> WorkspaceRepository:
        """
        Add a repository to a workspace.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID
            repository_id: Repository UUID

        Returns:
            Created WorkspaceRepository

        Raises:
            ValueError: If workspace/repository not found or already in workspace
        """
        async with DbContext.get_session_async() as session:
            # Verify workspace exists
            workspace_query = select(Workspace).where(
                and_(
                    Workspace.id == workspace_id,
                    Workspace.user_id == user_id,
                    Workspace.is_deleted == False
                )
            )
            workspace_result = await session.execute(workspace_query)
            if not workspace_result.scalar_one_or_none():
                raise ValueError(f"Workspace {workspace_id} not found")

            # Verify repository exists
            repo_query = select(Repository).where(
                and_(
                    Repository.id == repository_id,
                    Repository.user_id == user_id,
                    Repository.is_deleted == False
                )
            )
            repo_result = await session.execute(repo_query)
            if not repo_result.scalar_one_or_none():
                raise ValueError(f"Repository {repository_id} not found")

            # Check if already in workspace
            existing_query = select(WorkspaceRepository).where(
                and_(
                    WorkspaceRepository.workspace_id == workspace_id,
                    WorkspaceRepository.repository_id == repository_id,
                    WorkspaceRepository.is_deleted == False
                )
            )
            existing_result = await session.execute(existing_query)
            if existing_result.scalar_one_or_none():
                raise ValueError("Repository is already in this workspace")

            # Create relationship
            wr = WorkspaceRepository(
                workspace_id=workspace_id,
                repository_id=repository_id,
            )

            session.add(wr)
            await session.commit()
            await session.refresh(wr)

            logger.info(f"Added repository {repository_id} to workspace {workspace_id}")
            return wr

    async def remove_repository_from_workspace(
        self,
        user_id: str,
        workspace_id: UUID,
        repository_id: UUID,
    ) -> bool:
        """
        Remove a repository from a workspace.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID
            repository_id: Repository UUID

        Returns:
            True if removed, False if not found
        """
        async with DbContext.get_session_async() as session:
            # Verify workspace belongs to user
            workspace_query = select(Workspace).where(
                and_(
                    Workspace.id == workspace_id,
                    Workspace.user_id == user_id,
                    Workspace.is_deleted == False
                )
            )
            workspace_result = await session.execute(workspace_query)
            if not workspace_result.scalar_one_or_none():
                return False

            # Find and delete relationship
            wr_query = select(WorkspaceRepository).where(
                and_(
                    WorkspaceRepository.workspace_id == workspace_id,
                    WorkspaceRepository.repository_id == repository_id,
                    WorkspaceRepository.is_deleted == False
                )
            )
            wr_result = await session.execute(wr_query)
            wr = wr_result.scalar_one_or_none()

            if not wr:
                return False

            wr.is_deleted = True
            wr.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)

            session.add(wr)
            await session.commit()

            logger.info(f"Removed repository {repository_id} from workspace {workspace_id}")
            return True

    async def list_repositories_in_workspace(
        self,
        user_id: str,
        workspace_id: UUID,
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Repository], int]:
        """
        List repositories in a workspace.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID
            page: Page number (1-indexed)
            limit: Items per page

        Returns:
            Tuple of (repositories, total_count)

        Raises:
            ValueError: If workspace not found
        """
        async with DbContext.get_session_async() as session:
            # Verify workspace exists
            workspace_query = select(Workspace).where(
                and_(
                    Workspace.id == workspace_id,
                    Workspace.user_id == user_id,
                    Workspace.is_deleted == False
                )
            )
            workspace_result = await session.execute(workspace_query)
            if not workspace_result.scalar_one_or_none():
                raise ValueError(f"Workspace {workspace_id} not found")

            # Count query
            count_query = (
                select(func.count(WorkspaceRepository.id))
                .join(Repository, WorkspaceRepository.repository_id == Repository.id)
                .where(
                    and_(
                        WorkspaceRepository.workspace_id == workspace_id,
                        WorkspaceRepository.is_deleted == False,
                        Repository.is_deleted == False,
                    )
                )
            )
            count_result = await session.execute(count_query)
            total = count_result.scalar_one()

            # Data query with pagination
            offset = (page - 1) * limit
            query = (
                select(Repository)
                .join(WorkspaceRepository, WorkspaceRepository.repository_id == Repository.id)
                .where(
                    and_(
                        WorkspaceRepository.workspace_id == workspace_id,
                        WorkspaceRepository.is_deleted == False,
                        Repository.is_deleted == False,
                    )
                )
                .order_by(desc(WorkspaceRepository.added_at))
                .limit(limit)
                .offset(offset)
            )

            result = await session.execute(query)
            repositories = list(result.scalars().all())

            return repositories, total

    async def list_workspaces_for_repository(
        self,
        user_id: str,
        repository_id: UUID,
    ) -> List[Workspace]:
        """
        List all workspaces containing a repository.

        Args:
            user_id: User identifier
            repository_id: Repository UUID

        Returns:
            List of workspaces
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

            result = await session.execute(query)
            return list(result.scalars().all())

    async def get_repository_count(
        self,
        user_id: str,
        workspace_id: UUID,
    ) -> int:
        """
        Get count of repositories in a workspace.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID

        Returns:
            Repository count
        """
        async with DbContext.get_session_async() as session:
            query = (
                select(func.count(WorkspaceRepository.id))
                .join(Repository, WorkspaceRepository.repository_id == Repository.id)
                .where(
                    and_(
                        WorkspaceRepository.workspace_id == workspace_id,
                        WorkspaceRepository.is_deleted == False,
                        Repository.is_deleted == False,
                    )
                )
            )
            result = await session.execute(query)
            return result.scalar_one()

    async def get_workspace_token(
        self,
        user_id: str,
        workspace_id: UUID,
    ) -> Optional[str]:
        """
        Get the decrypted override token for a workspace.

        Used by token resolution chain.

        Args:
            user_id: User identifier
            workspace_id: Workspace UUID

        Returns:
            Decrypted token or None
        """
        workspace = await self.get_workspace(user_id, workspace_id)
        if workspace and workspace.override_token:
            return token_encryption.decrypt(workspace.override_token)
        return None
