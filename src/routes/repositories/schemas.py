"""
Pydantic schemas for repository API routes.
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ============================================================
# Request Schemas
# ============================================================

class CreateRepositoryRequest(BaseModel):
    """Request to create a new repository."""

    user_id: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="User ID who owns this repository"
    )
    url: str = Field(
        ...,
        min_length=1,
        description="Repository clone URL (HTTPS or SSH)"
    )
    name: Optional[str] = Field(
        default=None,
        max_length=255,
        description="Repository name. Extracted from URL if not provided."
    )
    default_branch: str = Field(
        default="main",
        max_length=255,
        description="Default branch name"
    )
    override_token: Optional[str] = Field(
        default=None,
        description="Repository-specific GitHub token override"
    )

    @field_validator('url')
    @classmethod
    def validate_url(cls, v: str) -> str:
        v = v.strip()
        if not (v.startswith('https://') or v.startswith('git@') or v.startswith('http://')):
            raise ValueError("URL must be a valid Git URL (https://, git@, or http://)")
        return v


class UpdateRepositoryRequest(BaseModel):
    """Request to update a repository."""

    name: Optional[str] = Field(
        default=None,
        max_length=255,
        description="New repository name"
    )
    default_branch: Optional[str] = Field(
        default=None,
        max_length=255,
        description="New default branch"
    )
    override_token: Optional[str] = Field(
        default=None,
        description="Token override. Set to empty string to clear."
    )


class CreateTaskForRepositoryRequest(BaseModel):
    """Request to create an indexing task for a repository."""

    branch_name: str = Field(
        ...,
        max_length=255,
        description="Branch to index"
    )


# ============================================================
# Response Schemas
# ============================================================

class RepositoryResponse(BaseModel):
    """Response for a repository."""

    id: UUID
    user_id: str
    github_source_id: Optional[UUID]
    github_id: Optional[int]
    name: str
    full_name: Optional[str]
    url: str
    html_url: Optional[str]
    description: Optional[str]
    default_branch: str
    is_private: bool
    is_fork: bool
    is_archived: bool
    language: Optional[str]
    stars_count: int
    forks_count: int
    source_type: str
    is_manually_added: bool
    has_override_token: bool
    last_synced_at: Optional[datetime]
    github_updated_at: Optional[datetime]
    github_pushed_at: Optional[datetime]
    created_on: datetime
    modified_on: datetime

    class Config:
        from_attributes = True


class TokenSourceInfo(BaseModel):
    """Information about where the token will be resolved from."""

    source: Optional[str] = Field(description="Token source: repository, github_source, workspace, global, or provided")
    source_name: Optional[str] = Field(description="Name of the source (e.g., org name, 'Global token')")
    has_token: bool = Field(description="Whether a token is available")


class WorkspaceSummary(BaseModel):
    """Summary of a workspace containing the repository."""

    id: UUID
    name: str
    color: Optional[str]


class TaskSummary(BaseModel):
    """Summary of indexing tasks for a repository."""

    total_tasks: int
    completed_tasks: int
    in_progress_tasks: int
    failed_tasks: int
    branches_indexed: List[str]


class RepositoryDetailResponse(RepositoryResponse):
    """Detailed response including token info and related data."""

    token_info: TokenSourceInfo
    workspaces: List[WorkspaceSummary] = Field(default_factory=list)
    task_summary: TaskSummary

    class Config:
        from_attributes = True


class RepositoryListResponse(BaseModel):
    """Response for list of repositories."""

    repositories: List[RepositoryResponse]
    total: int
    page: int
    limit: int


class BranchInfo(BaseModel):
    """Information about a branch."""

    name: str
    is_default: bool
    last_commit_sha: Optional[str]
    is_protected: bool


class BranchListResponse(BaseModel):
    """Response for list of branches."""

    repository_id: UUID
    branches: List[BranchInfo]
    default_branch: str


class ErrorResponse(BaseModel):
    """Error response."""

    detail: str
    error_code: Optional[str] = None
