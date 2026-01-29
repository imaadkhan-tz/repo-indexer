"""
Pydantic schemas for user settings API routes.
"""
from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class UserSettingsResponse(BaseModel):
    """Response for user settings."""

    id: UUID
    user_id: str
    has_global_token: bool = Field(description="Whether a global GitHub token is configured")
    global_token_masked: Optional[str] = Field(
        default=None,
        description="Masked token for display (e.g., '****abcd')"
    )
    default_branch_preference: str
    created_on: datetime
    modified_on: datetime

    class Config:
        from_attributes = True


class UpdateUserSettingsRequest(BaseModel):
    """Request to update user settings."""

    global_github_token: Optional[str] = Field(
        default=None,
        description="GitHub PAT. Set to empty string to clear."
    )
    default_branch_preference: Optional[str] = Field(
        default=None,
        max_length=100,
        description="Default branch preference for new repositories"
    )
    validate_token: bool = Field(
        default=True,
        description="Whether to validate the token with GitHub API before saving"
    )

    @field_validator('default_branch_preference')
    @classmethod
    def validate_branch_preference(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            v = v.strip()
            if not v:
                return None
        return v


class ErrorResponse(BaseModel):
    """Error response."""

    detail: str
    error_code: Optional[str] = None
