"""
API routes for repositories.
"""
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Path, Header

from .schemas import (
    CreateRepositoryRequest,
    UpdateRepositoryRequest,
    CreateTaskForRepositoryRequest,
    RepositoryResponse,
    RepositoryDetailResponse,
    RepositoryListResponse,
    BranchListResponse,
    BranchInfo,
    TokenSourceInfo,
    TaskSummary,
    ErrorResponse,
)
from ...services import repository_service, indexing_task_service, TokenSource
from ...entities import IndexingTaskStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/repositories", tags=["Repositories"])


def _build_repository_response(repo) -> RepositoryResponse:
    """Build a RepositoryResponse from a Repository entity."""
    return RepositoryResponse(
        id=repo.id,
        user_id=repo.user_id,
        github_source_id=repo.github_source_id,
        github_id=repo.github_id,
        name=repo.name,
        full_name=repo.full_name,
        url=repo.url,
        html_url=repo.html_url,
        description=repo.description,
        default_branch=repo.default_branch,
        is_private=repo.is_private,
        is_fork=repo.is_fork,
        is_archived=repo.is_archived,
        language=repo.language,
        stars_count=repo.stars_count,
        forks_count=repo.forks_count,
        source_type=repo.source_type,
        is_manually_added=repo.is_manually_added,
        has_override_token=repo.has_override_token,
        last_synced_at=repo.last_synced_at,
        github_updated_at=repo.github_updated_at,
        github_pushed_at=repo.github_pushed_at,
        created_on=repo.created_on,
        modified_on=repo.modified_on,
    )


async def _get_token_source_info(user_id: str, repository_id: UUID) -> TokenSourceInfo:
    """Get information about where the token will be resolved from."""
    try:
        token, source = await repository_service.resolve_github_token(user_id, repository_id)
        source_name = None

        if source == TokenSource.REPOSITORY:
            source_name = "Repository override"
        elif source == TokenSource.GITHUB_SOURCE:
            source_name = "GitHub source"  # Will be enhanced in Phase 2
        elif source == TokenSource.WORKSPACE:
            source_name = "Workspace"  # Will be enhanced in Phase 3
        elif source == TokenSource.GLOBAL:
            source_name = "Global token"

        return TokenSourceInfo(
            source=source.value if source else None,
            source_name=source_name,
            has_token=token is not None,
        )
    except ValueError:
        return TokenSourceInfo(source=None, source_name=None, has_token=False)


async def _get_task_summary(user_id: str, repository_id: UUID) -> TaskSummary:
    """Get summary of indexing tasks for a repository."""
    summary = await indexing_task_service.get_repository_task_summary(user_id, repository_id)
    return TaskSummary(
        total_tasks=summary["total_tasks"],
        completed_tasks=summary["completed_tasks"],
        in_progress_tasks=summary["in_progress_tasks"],
        failed_tasks=summary["failed_tasks"],
        branches_indexed=summary["branches_indexed"],
    )


@router.get(
    "",
    response_model=RepositoryListResponse,
    responses={
        200: {"description": "List of repositories"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def list_repositories(
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    source_type: Optional[str] = Query(None, description="Filter by source type: github_sync | standalone"),
    github_source_id: Optional[UUID] = Query(None, description="Filter by GitHub source"),
    search: Optional[str] = Query(None, description="Search in name/full_name/description"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Items per page"),
):
    """
    List repositories with filters and pagination.

    Args:
        user_id: User identifier
        source_type: Filter by source type
        github_source_id: Filter by GitHub source
        search: Search query
        page: Page number (1-indexed)
        limit: Items per page

    Returns:
        Paginated list of repositories
    """
    try:
        repositories, total = await repository_service.list_repositories(
            user_id=user_id,
            source_type=source_type,
            github_source_id=github_source_id,
            search=search,
            page=page,
            limit=limit,
        )

        return RepositoryListResponse(
            repositories=[_build_repository_response(r) for r in repositories],
            total=total,
            page=page,
            limit=limit,
        )

    except Exception as e:
        logger.exception(f"Error listing repositories for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "",
    response_model=RepositoryResponse,
    status_code=201,
    responses={
        201: {"description": "Repository created"},
        400: {"model": ErrorResponse, "description": "Invalid request or repository exists"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def create_repository(
    request: CreateRepositoryRequest,
):
    """
    Manually add a repository.

    If URL already exists, returns 400 error.

    Args:
        request: Repository creation request

    Returns:
        Created repository
    """
    try:
        repo = await repository_service.create_repository(
            user_id=request.user_id,
            url=request.url,
            name=request.name,
            default_branch=request.default_branch,
            override_token=request.override_token,
        )

        logger.info(f"Created repository {repo.id} for user {request.user_id}: {request.url}")
        return _build_repository_response(repo)

    except ValueError as e:
        logger.warning(f"Invalid request: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception(f"Error creating repository: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{repository_id}",
    response_model=RepositoryDetailResponse,
    responses={
        200: {"description": "Repository details"},
        404: {"model": ErrorResponse, "description": "Repository not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def get_repository(
    repository_id: UUID = Path(..., description="Repository UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Get repository details.

    Includes token source info, workspace memberships, and task summary.

    Args:
        repository_id: Repository UUID
        user_id: User identifier

    Returns:
        Detailed repository information
    """
    try:
        repo = await repository_service.get_repository(user_id, repository_id)

        if not repo:
            raise HTTPException(status_code=404, detail="Repository not found")

        # Get additional info
        token_info = await _get_token_source_info(user_id, repository_id)
        task_summary = await _get_task_summary(user_id, repository_id)

        response = RepositoryDetailResponse(
            id=repo.id,
            user_id=repo.user_id,
            github_source_id=repo.github_source_id,
            github_id=repo.github_id,
            name=repo.name,
            full_name=repo.full_name,
            url=repo.url,
            html_url=repo.html_url,
            description=repo.description,
            default_branch=repo.default_branch,
            is_private=repo.is_private,
            is_fork=repo.is_fork,
            is_archived=repo.is_archived,
            language=repo.language,
            stars_count=repo.stars_count,
            forks_count=repo.forks_count,
            source_type=repo.source_type,
            is_manually_added=repo.is_manually_added,
            has_override_token=repo.has_override_token,
            last_synced_at=repo.last_synced_at,
            github_updated_at=repo.github_updated_at,
            github_pushed_at=repo.github_pushed_at,
            created_on=repo.created_on,
            modified_on=repo.modified_on,
            token_info=token_info,
            workspaces=[],  # Will be populated in Phase 3
            task_summary=task_summary,
        )

        return response

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.put(
    "/{repository_id}",
    response_model=RepositoryResponse,
    responses={
        200: {"description": "Repository updated"},
        404: {"model": ErrorResponse, "description": "Repository not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def update_repository(
    repository_id: UUID = Path(..., description="Repository UUID"),
    request: UpdateRepositoryRequest = None,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Update repository settings.

    Args:
        repository_id: Repository UUID
        request: Update request
        user_id: User identifier

    Returns:
        Updated repository
    """
    try:
        repo = await repository_service.update_repository(
            user_id=user_id,
            repository_id=repository_id,
            name=request.name if request else None,
            default_branch=request.default_branch if request else None,
            override_token=request.override_token if request else None,
        )

        logger.info(f"Updated repository {repository_id} for user {user_id}")
        return _build_repository_response(repo)

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.exception(f"Error updating repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.delete(
    "/{repository_id}",
    status_code=204,
    responses={
        204: {"description": "Repository deleted"},
        404: {"model": ErrorResponse, "description": "Repository not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def delete_repository(
    repository_id: UUID = Path(..., description="Repository UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Delete repository (soft delete).

    Args:
        repository_id: Repository UUID
        user_id: User identifier
    """
    try:
        success = await repository_service.delete_repository(user_id, repository_id)

        if not success:
            raise HTTPException(status_code=404, detail="Repository not found")

        logger.info(f"Deleted repository {repository_id} for user {user_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error deleting repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{repository_id}/branches",
    response_model=BranchListResponse,
    responses={
        200: {"description": "List of branches"},
        400: {"model": ErrorResponse, "description": "No token available"},
        404: {"model": ErrorResponse, "description": "Repository not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def fetch_branches(
    repository_id: UUID = Path(..., description="Repository UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    x_github_token: Optional[str] = Header(default=None, description="Override token for this request"),
):
    """
    Fetch branches from GitHub.

    Uses token resolution chain (or provided token in header).

    Args:
        repository_id: Repository UUID
        user_id: User identifier
        x_github_token: Optional override token

    Returns:
        List of branches
    """
    try:
        # Get repository for default branch info
        repo = await repository_service.get_repository(user_id, repository_id)
        if not repo:
            raise HTTPException(status_code=404, detail="Repository not found")

        branches = await repository_service.fetch_branches(
            user_id=user_id,
            repository_id=repository_id,
            provided_token=x_github_token,
        )

        return BranchListResponse(
            repository_id=repository_id,
            branches=[BranchInfo(**b) for b in branches],
            default_branch=repo.default_branch,
        )

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error fetching branches for repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "/{repository_id}/tasks",
    status_code=202,
    responses={
        202: {"description": "Indexing task created"},
        400: {"model": ErrorResponse, "description": "Invalid request or no token available"},
        404: {"model": ErrorResponse, "description": "Repository not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def create_task_for_repository(
    repository_id: UUID = Path(..., description="Repository UUID"),
    request: CreateTaskForRepositoryRequest = None,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    x_github_token: Optional[str] = Header(default=None, description="Override token for this request"),
):
    """
    Create indexing task for repository branch.

    Token is resolved automatically unless provided in header.

    Args:
        repository_id: Repository UUID
        request: Task creation request with branch name
        user_id: User identifier
        x_github_token: Optional override token

    Returns:
        Created indexing task
    """
    try:
        # Get repository
        repo = await repository_service.get_repository(user_id, repository_id)
        if not repo:
            raise HTTPException(status_code=404, detail="Repository not found")

        # Resolve token
        token, _ = await repository_service.resolve_github_token(
            user_id, repository_id, x_github_token
        )

        # Create indexing task using existing service
        task = await indexing_task_service.create_task(
            user_id=user_id,
            repo_name=repo.name,
            repo_url=repo.url,
            branch_name=request.branch_name if request else repo.default_branch,
            github_token=token,
            repository_id=repository_id,
        )

        logger.info(f"Created indexing task {task.id} for repository {repository_id}")

        # Return task response using existing schema
        from ..indexing.schemas import IndexingTaskResponse
        return IndexingTaskResponse.model_validate(task)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error creating task for repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{repository_id}/tasks",
    responses={
        200: {"description": "List of indexing tasks for the repository"},
        404: {"model": ErrorResponse, "description": "Repository not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def list_tasks_for_repository(
    repository_id: UUID = Path(..., description="Repository UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    status: Optional[str] = Query(None, description="Filter by status (e.g., PENDING, COMPLETED, FAILED)"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Items per page"),
):
    """
    List indexing tasks for a repository.

    Args:
        repository_id: Repository UUID
        user_id: User identifier
        status: Optional status filter
        page: Page number (1-indexed)
        limit: Items per page

    Returns:
        Paginated list of indexing tasks
    """
    try:
        # Verify repository exists
        repo = await repository_service.get_repository(user_id, repository_id)
        if not repo:
            raise HTTPException(status_code=404, detail="Repository not found")

        # Get tasks
        offset = (page - 1) * limit
        tasks, total = await indexing_task_service.list_tasks(
            user_id=user_id,
            repository_id=repository_id,
            status=status,
            limit=limit,
            offset=offset,
        )

        # Return response using existing schema
        from ..indexing.schemas import IndexingTaskResponse

        return {
            "tasks": [IndexingTaskResponse.model_validate(t) for t in tasks],
            "total": total,
            "page": page,
            "limit": limit,
            "repository_id": repository_id,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error listing tasks for repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{repository_id}/tasks/{task_id}",
    responses={
        200: {"description": "Task details"},
        404: {"model": ErrorResponse, "description": "Repository or task not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def get_task_for_repository(
    repository_id: UUID = Path(..., description="Repository UUID"),
    task_id: UUID = Path(..., description="Task UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Get a specific indexing task for a repository.

    Args:
        repository_id: Repository UUID
        task_id: Task UUID
        user_id: User identifier

    Returns:
        Task details
    """
    try:
        # Verify repository exists
        repo = await repository_service.get_repository(user_id, repository_id)
        if not repo:
            raise HTTPException(status_code=404, detail="Repository not found")

        # Get task
        task = await indexing_task_service.get_task(task_id)

        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        # Verify task belongs to this repository and user
        if task.repository_id != repository_id:
            raise HTTPException(status_code=404, detail="Task not found for this repository")

        if task.user_id != user_id:
            raise HTTPException(status_code=404, detail="Task not found")

        # Return response using existing schema
        from ..indexing.schemas import IndexingTaskResponse
        return IndexingTaskResponse.model_validate(task)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting task {task_id} for repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.delete(
    "/{repository_id}/tasks/{task_id}",
    status_code=204,
    responses={
        204: {"description": "Task deleted/cancelled"},
        404: {"model": ErrorResponse, "description": "Repository or task not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def delete_task_for_repository(
    repository_id: UUID = Path(..., description="Repository UUID"),
    task_id: UUID = Path(..., description="Task UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Delete/cancel an indexing task for a repository.

    - Pending tasks are soft-deleted
    - Running tasks are cancelled

    Args:
        repository_id: Repository UUID
        task_id: Task UUID
        user_id: User identifier
    """
    try:
        # Verify repository exists
        repo = await repository_service.get_repository(user_id, repository_id)
        if not repo:
            raise HTTPException(status_code=404, detail="Repository not found")

        # Get task to verify ownership
        task = await indexing_task_service.get_task(task_id)

        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        # Verify task belongs to this repository and user
        if task.repository_id != repository_id:
            raise HTTPException(status_code=404, detail="Task not found for this repository")

        if task.user_id != user_id:
            raise HTTPException(status_code=404, detail="Task not found")

        # Cancel/delete the task
        success = await indexing_task_service.cancel_task(task_id)

        if not success:
            raise HTTPException(status_code=404, detail="Task not found")

        logger.info(f"Deleted/cancelled task {task_id} for repository {repository_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error deleting task {task_id} for repository {repository_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")
