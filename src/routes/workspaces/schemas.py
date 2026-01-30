"""
Pydantic schemas for workspace API routes.
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ============================================================
# Request Schemas
# ============================================================

class CreateWorkspaceRequest(BaseModel):
    """Request to create a new workspace."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Workspace name"
    )
    description: Optional[str] = Field(
        default=None,
        description="Workspace description"
    )
    color: Optional[str] = Field(
        default=None,
        max_length=7,
        description="Hex color for UI (e.g., '#FF5733')"
    )
    override_token: Optional[str] = Field(
        default=None,
        description="Override token for this workspace"
    )

    @field_validator('color')
    @classmethod
    def validate_color(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if v and not v.startswith('#'):
            raise ValueError("Color must be a hex color starting with '#'")
        return v


class UpdateWorkspaceRequest(BaseModel):
    """Request to update a workspace."""

    name: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="New workspace name"
    )
    description: Optional[str] = Field(
        default=None,
        description="New description"
    )
    color: Optional[str] = Field(
        default=None,
        max_length=7,
        description="New hex color"
    )
    override_token: Optional[str] = Field(
        default=None,
        description="New override token (empty string to clear)"
    )

    @field_validator('color')
    @classmethod
    def validate_color(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if v and not v.startswith('#'):
            raise ValueError("Color must be a hex color starting with '#'")
        return v


class AddRepositoryRequest(BaseModel):
    """Request to add a repository to a workspace."""

    repository_id: UUID = Field(
        ...,
        description="Repository UUID to add"
    )


# ============================================================
# Response Schemas
# ============================================================

class WorkspaceResponse(BaseModel):
    """Response for a workspace."""

    id: UUID
    user_id: str
    name: str
    description: Optional[str]
    color: Optional[str]
    has_override_token: bool
    repository_count: int = Field(default=0)
    created_on: datetime
    modified_on: datetime

    class Config:
        from_attributes = True


class WorkspaceListResponse(BaseModel):
    """Response for list of workspaces."""

    workspaces: List[WorkspaceResponse]
    total: int
    page: int
    limit: int


class WorkspaceRepositoryResponse(BaseModel):
    """Response for a repository in a workspace."""

    id: UUID
    name: str
    full_name: Optional[str]
    url: str
    description: Optional[str]
    default_branch: str
    is_private: bool
    language: Optional[str]
    source_type: str
    added_at: datetime

    class Config:
        from_attributes = True


class WorkspaceRepositoriesResponse(BaseModel):
    """Response for repositories in a workspace."""

    workspace_id: UUID
    repositories: List[WorkspaceRepositoryResponse]
    total: int
    page: int
    limit: int


class ErrorResponse(BaseModel):
    """Error response."""

    detail: str
    error_code: Optional[str] = None
