"""
Pydantic schemas for indexing API routes.
"""
from datetime import datetime
from typing import Optional, List, Dict, Any
from uuid import UUID


from pydantic import BaseModel, Field, field_validator


# ============================================================
# Request Schemas
# ============================================================

class CreateIndexingTaskRequest(BaseModel):
    """Request to create a new indexing task."""

    user_id: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="User ID who owns this task"
    )
    repo_name: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Repository name (e.g., 'my-project')"
    )
    repo_url: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Repository URL (HTTPS or SSH)"
    )
    branch_name: Optional[str] = Field(
        None,
        max_length=500,
        description="Branch to index (default: repository's default branch)"
    )
    github_token: Optional[str] = Field(
        None,
        max_length=500,
        description="GitHub Personal Access Token for private repositories"
    )
    repository_id: Optional[UUID] = Field(
        None,
        description="Repository UUID (from the repositories table). Enables stable lookup for incremental indexing."
    )
    force_full_reindex: bool = Field(
        False,
        description="Force a full re-index even if a previous completed task exists for this repo/branch"
    )

    @field_validator('user_id')
    @classmethod
    def validate_user_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("user_id cannot be empty")
        return v.strip()

    @field_validator('repo_name')
    @classmethod
    def validate_repo_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("repo_name cannot be empty")
        return v.strip()

    @field_validator('repo_url')
    @classmethod
    def validate_repo_url(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("repo_url cannot be empty")
        v = v.strip()
        if not (v.startswith('https://') or v.startswith('git@') or v.startswith('http://')):
            raise ValueError("repo_url must be a valid Git URL (https://, git@, or http://)")
        return v

    @field_validator('branch_name')
    @classmethod
    def validate_branch_name(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            v = v.strip()
            if not v:
                return None
        return v


class RetryTaskRequest(BaseModel):
    """Request to retry a failed task."""
    
    reset_from_step: Optional[str] = Field(
        None,
        description="Step to reset to (default: resume from failed step)"
    )
    force: bool = Field(
        False,
        description="Force retry even if max retries exceeded"
    )


class TaskFilterRequest(BaseModel):
    """Query parameters for filtering tasks."""
    
    status: Optional[str] = Field(None, description="Filter by status")
    repo_name: Optional[str] = Field(None, description="Filter by repository name")
    repo_url: Optional[str] = Field(None, description="Filter by repository URL")


# ============================================================
# Response Schemas
# ============================================================

class IndexingTaskResponse(BaseModel):
    """Response for an indexing task."""

    id: UUID
    user_id: str
    repo_name: str
    repo_url: str
    branch_name: Optional[str]
    repository_id: Optional[UUID] = None

    # Processing State
    status: str
    current_step: Optional[str]
    progress_percent: int
    
    # Statistics
    total_files: Optional[int]
    processed_files: Optional[int]
    total_nodes: Optional[int]
    total_edges: Optional[int]
    total_issues: Optional[int]
    
    # Detected Languages
    detected_languages: Optional[Dict[str, Any]]
    
    # Error Information
    error_message: Optional[str]
    error_step: Optional[str]
    
    # Retry Information
    retry_count: int

    # Diff-based re-indexing
    is_incremental: bool = Field(False, description="Whether this task used diff-based indexing")
    previous_task_id: Optional[UUID] = Field(None, description="Baseline task ID if incremental")
    incremental_depth: int = Field(0, description="Chain depth of incremental runs")
    incremental_metrics: Optional[Dict[str, Any]] = Field(None, description="Metrics from incremental run")

    # Timing
    created_on: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]

    class Config:
        from_attributes = True


class IndexingTaskDetailResponse(IndexingTaskResponse):
    """Detailed response including error details."""
    
    error_details: Optional[Dict[str, Any]]
    clone_path: Optional[str]
    worker_id: Optional[str]
    
    class Config:
        from_attributes = True


class IndexingTaskListResponse(BaseModel):
    """Response for list of indexing tasks."""
    
    tasks: List[IndexingTaskResponse]
    total: int
    limit: int
    offset: int


class TaskFileResponse(BaseModel):
    """Response for a processed file."""
    
    id: UUID
    file_path: str
    language: Optional[str]
    status: str
    node_count: Optional[int]
    edge_count: Optional[int]
    issue_count: Optional[int]
    error_message: Optional[str]
    processed_at: Optional[datetime]
    processing_duration_ms: Optional[int]
    
    class Config:
        from_attributes = True


class TaskFilesResponse(BaseModel):
    """Response for list of task files."""
    
    files: List[TaskFileResponse]
    total: int
    limit: int
    offset: int


class TaskIssueResponse(BaseModel):
    """Response for a code issue."""
    
    id: UUID
    issue_type: str
    severity: str
    message: str
    file_path: Optional[str]
    line_number: Optional[int]
    code_snippet: Optional[str]
    
    class Config:
        from_attributes = True


class TaskIssuesResponse(BaseModel):
    """Response for list of task issues."""
    
    issues: List[TaskIssueResponse]
    total: int


class TaskStatsResponse(BaseModel):
    """Response for task statistics."""
    
    task_id: UUID
    status: str
    total_files: int
    processed_files: int
    pending_files: int
    failed_files: int
    total_nodes: int
    total_edges: int
    total_issues: int
    nodes_synced_neo4j: int
    nodes_synced_qdrant: int
    edges_synced_neo4j: int


class ErrorResponse(BaseModel):
    """Error response."""

    detail: str
    error_code: Optional[str] = None
    step: Optional[str] = None


class ValidateTaskOwnershipRequest(BaseModel):
    """Request to validate task ownership."""

    task_id: UUID = Field(..., description="Task UUID to validate")
    user_id: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="User ID to validate against"
    )

    @field_validator('user_id')
    @classmethod
    def validate_user_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("user_id cannot be empty")
        return v.strip()


class ValidateTaskOwnershipResponse(BaseModel):
    """Response for task ownership validation."""

    valid: bool = Field(..., description="Whether the task belongs to the user")
    task_id: UUID = Field(..., description="Task UUID that was validated")
    user_id: str = Field(..., description="User ID that was validated")
    message: str = Field(..., description="Validation result message")
