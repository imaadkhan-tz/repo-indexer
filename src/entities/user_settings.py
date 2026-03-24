"""
User Settings entity - stores user's global settings including GitHub token.
"""
from typing import Optional

from sqlmodel import Field

from .base import BaseEntityMixin
from ..utils.settings import settings


class UserSettings(BaseEntityMixin, table=True):
    """
    Stores user's global settings including GitHub token.

    Each user has at most one settings record (upsert pattern).
    """
    __tablename__ = "user_settings"
    __table_args__ = {"schema": settings.database_schema}

    # User identifier (unique per user)
    user_id: str = Field(nullable=False, unique=True, index=True, max_length=255)

    # Global GitHub token (encrypted)
    global_github_token: Optional[str] = Field(default=None)

    # Default branch preference for new repos
    default_branch_preference: str = Field(default="main", max_length=100)

    @property
    def has_global_token(self) -> bool:
        """Check if user has a global token configured."""
        return self.global_github_token is not None and len(self.global_github_token) > 0

    @property
    def global_token_last_4(self) -> Optional[str]:
        """Get last 4 characters of token for display (masked)."""
        if not self.has_global_token:
            return None
        # Note: This returns last 4 of encrypted token, not the actual token
        # In the service layer, we decrypt first then mask
        return None  # Will be computed in service with decrypted token
