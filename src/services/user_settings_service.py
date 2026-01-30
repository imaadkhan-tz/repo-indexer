"""
User Settings Service - handles CRUD operations for user settings.
"""
import logging
from typing import Optional

from sqlmodel import select, and_

from ..db.context import DbContext
from ..entities import UserSettings
from ..utils.encryption import token_encryption

logger = logging.getLogger(__name__)


class UserSettingsService:
    """
    Service for managing user settings.

    Handles user settings retrieval, creation, and updates including
    global GitHub token management.
    """

    async def get_or_create(self, user_id: str) -> UserSettings:
        """
        Get existing settings or create new ones for user.

        Args:
            user_id: User identifier

        Returns:
            UserSettings record (existing or newly created)
        """
        async with DbContext.get_session_async() as session:
            query = select(UserSettings).where(
                and_(
                    UserSettings.user_id == user_id,
                    UserSettings.is_deleted == False
                )
            )
            result = await session.execute(query)
            settings = result.scalar_one_or_none()

            if settings:
                return settings

            # Create new settings
            settings = UserSettings(
                user_id=user_id,
                default_branch_preference="main",
            )
            session.add(settings)
            await session.commit()
            await session.refresh(settings)

            logger.info(f"Created new user settings for user {user_id}")
            return settings

    async def get_by_user_id(self, user_id: str) -> Optional[UserSettings]:
        """
        Get settings by user ID.

        Args:
            user_id: User identifier

        Returns:
            UserSettings or None if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(UserSettings).where(
                and_(
                    UserSettings.user_id == user_id,
                    UserSettings.is_deleted == False
                )
            )
            result = await session.execute(query)
            return result.scalar_one_or_none()

    async def update_global_token(
        self,
        user_id: str,
        token: Optional[str],
        validate: bool = True
    ) -> UserSettings:
        """
        Update global GitHub token.

        Args:
            user_id: User identifier
            token: GitHub PAT (None or empty string to clear)
            validate: Whether to validate token with GitHub API

        Returns:
            Updated UserSettings

        Raises:
            ValueError: If token validation fails
        """
        # Validate token with GitHub API if requested
        if validate and token:
            from .github_api_client import GitHubAPIClient, GitHubAPIError
            try:
                async with GitHubAPIClient(token) as client:
                    await client.validate_token()
            except GitHubAPIError as e:
                raise ValueError(f"Invalid GitHub token: {e.message}")

        async with DbContext.get_session_async() as session:
            # Get or create settings
            query = select(UserSettings).where(
                and_(
                    UserSettings.user_id == user_id,
                    UserSettings.is_deleted == False
                )
            )
            result = await session.execute(query)
            settings = result.scalar_one_or_none()

            if not settings:
                settings = UserSettings(
                    user_id=user_id,
                    default_branch_preference="main",
                )
                session.add(settings)

            # Update token (encrypt if not empty)
            if token and token.strip():
                settings.global_github_token = token_encryption.encrypt(token.strip())
                logger.info(f"Updated global GitHub token for user {user_id}")
            else:
                settings.global_github_token = None
                logger.info(f"Cleared global GitHub token for user {user_id}")

            await session.commit()
            await session.refresh(settings)

            return settings

    async def get_decrypted_global_token(self, user_id: str) -> Optional[str]:
        """
        Get decrypted global token.

        Args:
            user_id: User identifier

        Returns:
            Decrypted token or None if not set
        """
        settings = await self.get_by_user_id(user_id)
        if not settings or not settings.global_github_token:
            return None

        return token_encryption.decrypt(settings.global_github_token)

    async def clear_global_token(self, user_id: str) -> UserSettings:
        """
        Clear global GitHub token.

        Args:
            user_id: User identifier

        Returns:
            Updated UserSettings
        """
        return await self.update_global_token(user_id, None, validate=False)

    async def update_settings(
        self,
        user_id: str,
        default_branch_preference: Optional[str] = None,
        global_github_token: Optional[str] = None,
        validate_token: bool = True,
    ) -> UserSettings:
        """
        Update user settings.

        Args:
            user_id: User identifier
            default_branch_preference: Default branch preference
            global_github_token: GitHub token (empty string to clear)
            validate_token: Whether to validate token

        Returns:
            Updated UserSettings
        """
        async with DbContext.get_session_async() as session:
            # Get or create settings
            query = select(UserSettings).where(
                and_(
                    UserSettings.user_id == user_id,
                    UserSettings.is_deleted == False
                )
            )
            result = await session.execute(query)
            settings = result.scalar_one_or_none()

            if not settings:
                settings = UserSettings(
                    user_id=user_id,
                    default_branch_preference="main",
                )
                session.add(settings)

            # Update default branch preference
            if default_branch_preference is not None:
                settings.default_branch_preference = default_branch_preference

            # Update token if provided
            if global_github_token is not None:
                if global_github_token.strip():
                    # Validate if requested
                    if validate_token:
                        from .github_api_client import GitHubAPIClient, GitHubAPIError
                        try:
                            async with GitHubAPIClient(global_github_token) as client:
                                await client.validate_token()
                        except GitHubAPIError as e:
                            raise ValueError(f"Invalid GitHub token: {e.message}")

                    settings.global_github_token = token_encryption.encrypt(global_github_token.strip())
                else:
                    settings.global_github_token = None

            await session.commit()
            await session.refresh(settings)

            return settings

    def get_token_last_4(self, user_id: str, decrypted_token: str) -> Optional[str]:
        """
        Get last 4 characters of a decrypted token for display.

        Args:
            user_id: User identifier (for logging)
            decrypted_token: Decrypted token

        Returns:
            Last 4 characters or None
        """
        if not decrypted_token:
            return None
        return f"****{decrypted_token[-4:]}" if len(decrypted_token) >= 4 else "****"
