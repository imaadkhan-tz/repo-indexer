"""
API routes for indexing tasks.
"""
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Path, BackgroundTasks

from .schemas import (
    CreateIndexingTaskRequest,
    IndexingTaskResponse,
    IndexingTaskDetailResponse,
    IndexingTaskListResponse,
    RetryTaskRequest,
    TaskFilesResponse,
    TaskFileResponse,
    TaskIssuesResponse,
    TaskStatsResponse,
    ErrorResponse,
    ValidateTaskOwnershipRequest,
    ValidateTaskOwnershipResponse,
)
from ...services import indexing_task_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/indexing", tags=["Indexing"])


@router.post(
    "/indexing-tasks",
    response_model=IndexingTaskResponse,
    status_code=202,
    responses={
        202: {"description": "Task created and queued for processing"},
        400: {"model": ErrorResponse, "description": "Invalid request"},
        409: {"model": ErrorResponse, "description": "Concurrent task conflict"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def create_indexing_task(
    request: CreateIndexingTaskRequest,
    background_tasks: BackgroundTasks
):
    """
    Create a new indexing task.
    
    Registers the task in the database and returns immediately.
    The background worker will pick up and process the task.
    
    Args:
        request: Task creation request with repository details
        
    Returns:
        Created task with initial PENDING status
    """
    try:
        task = await indexing_task_service.create_task(
            user_id=request.user_id,
            repo_name=request.repo_name,
            repo_url=request.repo_url,
            branch_name=request.branch_name,
            github_token=request.github_token,
            repository_id=request.repository_id,
            force_full_reindex=request.force_full_reindex,
        )

        logger.info(f"Created indexing task {task.id} for user {request.user_id}: {request.repo_url}")
        
        return IndexingTaskResponse.model_validate(task)

    except ValueError as e:
        logger.warning(f"Invalid request: {e}")
        if "already active" in str(e):
            raise HTTPException(status_code=409, detail=str(e))
        if "Too many pending tasks" in str(e) or "pending tasks" in str(e):
            raise HTTPException(status_code=429, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception(f"Error creating indexing task: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/indexing-tasks",
    response_model=IndexingTaskListResponse,
    responses={
        200: {"description": "List of indexing tasks"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def list_indexing_tasks(
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    status: Optional[str] = Query(None, description="Filter by status"),
    repo_name: Optional[str] = Query(None, description="Filter by repository name"),
    limit: int = Query(50, ge=1, le=100, description="Maximum tasks to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
):
    """
    List indexing tasks with optional filters.

    Args:
        user_id: Filter by user ID (exact match)
        status: Filter by task status (PENDING, CLONING, etc.)
        repo_name: Filter by repository name
        limit: Maximum number of tasks
        offset: Pagination offset

    Returns:
        Paginated list of tasks
    """
    if status:
        valid_statuses = {s.value for s in IndexingTaskStatus}
        if status not in valid_statuses:
            raise HTTPException(status_code=400, detail=f"Invalid status '{status}'. Valid values: {', '.join(sorted(valid_statuses))}")

    try:
        tasks, total = await indexing_task_service.list_tasks(
            user_id=user_id,
            status=status,
            repo_name=repo_name,
            limit=limit,
            offset=offset,
        )
        
        return IndexingTaskListResponse(
            tasks=[IndexingTaskResponse.model_validate(t) for t in tasks],
            total=total,
            limit=limit,
            offset=offset,
        )

    except Exception as e:
        logger.exception(f"Error listing indexing tasks: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/indexing-tasks/{task_id}",
    response_model=IndexingTaskDetailResponse,
    responses={
        200: {"description": "Task details"},
        404: {"model": ErrorResponse, "description": "Task not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def get_indexing_task(
    task_id: UUID = Path(..., description="Task UUID"),
):
    """
    Get detailed information about an indexing task.
    
    Includes current status, progress, statistics, and error details.
    
    Args:
        task_id: Task UUID
        
    Returns:
        Detailed task information
    """
    try:
        task = await indexing_task_service.get_task(task_id)
        
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        
        return IndexingTaskDetailResponse.model_validate(task)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting task {task_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/indexing-tasks/{task_id}/status",
    response_model=IndexingTaskResponse,
    responses={
        200: {"description": "Task status"},
        404: {"model": ErrorResponse, "description": "Task not found"},
    }
)
async def get_task_status(
    task_id: UUID = Path(..., description="Task UUID"),
):
    """
    Get current status of an indexing task.
    
    Lightweight endpoint for polling task progress.
    
    Args:
        task_id: Task UUID
        
    Returns:
        Task status information
    """
    try:
        task = await indexing_task_service.get_task(task_id)
        
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        
        return IndexingTaskResponse.model_validate(task)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting task status {task_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "/indexing-tasks/{task_id}/retry",
    response_model=IndexingTaskResponse,
    responses={
        200: {"description": "Task queued for retry"},
        400: {"model": ErrorResponse, "description": "Task cannot be retried"},
        404: {"model": ErrorResponse, "description": "Task not found"},
    }
)
async def retry_indexing_task(
    task_id: UUID = Path(..., description="Task UUID"),
    request: Optional[RetryTaskRequest] = None,
):
    """
    Retry a failed or completed indexing task.
    
    Resets the task status and queues it for reprocessing.
    By default, resumes from the failed step.
    
    Args:
        task_id: Task UUID
        request: Retry options
        
    Returns:
        Updated task information
    """
    try:
        force = request.force if request else False
        reset_from_step = request.reset_from_step if request else None
        
        task = await indexing_task_service.retry_task(
            task_id=task_id,
            force=force,
            reset_from_step=reset_from_step,
        )
        
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        
        logger.info(f"Retry requested for task {task_id}")
        
        return IndexingTaskResponse.model_validate(task)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error retrying task {task_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.delete(
    "/indexing-tasks/{task_id}",
    status_code=204,
    responses={
        204: {"description": "Task cancelled/deleted"},
        404: {"model": ErrorResponse, "description": "Task not found"},
        409: {"model": ErrorResponse, "description": "Task cannot be cancelled"},
    }
)
async def cancel_indexing_task(
    task_id: UUID = Path(..., description="Task UUID"),
):
    """
    Cancel or delete an indexing task.
    
    If task is in progress, marks it as CANCELLED.
    If task is pending, soft-deletes it.
    
    Args:
        task_id: Task UUID
    """
    try:
        success = await indexing_task_service.cancel_task(task_id)
        
        if not success:
            raise HTTPException(status_code=404, detail="Task not found")
        
        logger.info(f"Task {task_id} cancelled")

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        logger.exception(f"Error cancelling task {task_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/indexing-tasks/{task_id}/files",
    response_model=TaskFilesResponse,
    responses={
        200: {"description": "List of processed files"},
        404: {"model": ErrorResponse, "description": "Task not found"},
    }
)
async def get_task_files(
    task_id: UUID = Path(..., description="Task UUID"),
    status: Optional[str] = Query(None, description="Filter by file status"),
    limit: int = Query(100, ge=1, le=500, description="Maximum files to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
):
    """
    Get files processed in an indexing task.
    
    Args:
        task_id: Task UUID
        status: Filter by file processing status
        limit: Maximum files to return
        offset: Pagination offset
        
    Returns:
        Paginated list of files
    """
    try:
        files, total = await indexing_task_service.get_task_files(
            task_id=task_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        
        return TaskFilesResponse(
            files=[TaskFileResponse.model_validate(f) for f in files],
            total=total,
            limit=limit,
            offset=offset,
        )

    except Exception as e:
        logger.exception(f"Error getting files for task {task_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/indexing-tasks/{task_id}/issues",
    response_model=TaskIssuesResponse,
    responses={
        200: {"description": "List of detected issues"},
        404: {"model": ErrorResponse, "description": "Task not found"},
    }
)
async def get_task_issues(
    task_id: UUID = Path(..., description="Task UUID"),
    severity: Optional[str] = Query(None, description="Filter by severity"),
    issue_type: Optional[str] = Query(None, description="Filter by issue type"),
):
    """
    Get code issues detected in an indexing task.
    
    Args:
        task_id: Task UUID
        severity: Filter by severity (INFO, LOW, MEDIUM, HIGH, CRITICAL)
        issue_type: Filter by issue type
        
    Returns:
        List of issues
    """
    try:
        issues = await indexing_task_service.get_task_issues(
            task_id=task_id,
            severity=severity,
            issue_type=issue_type,
        )
        
        from .schemas import TaskIssueResponse
        return TaskIssuesResponse(
            issues=[TaskIssueResponse.model_validate(i) for i in issues],
            total=len(issues),
        )

    except Exception as e:
        logger.exception(f"Error getting issues for task {task_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/indexing-tasks/{task_id}/stats",
    response_model=TaskStatsResponse,
    responses={
        200: {"description": "Task statistics"},
        404: {"model": ErrorResponse, "description": "Task not found"},
    }
)
async def get_task_stats(
    task_id: UUID = Path(..., description="Task UUID"),
):
    """
    Get detailed statistics for an indexing task.

    Args:
        task_id: Task UUID

    Returns:
        Detailed statistics including sync status
    """
    try:
        stats = await indexing_task_service.get_task_stats(task_id)

        if not stats:
            raise HTTPException(status_code=404, detail="Task not found")

        return TaskStatsResponse(**stats)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting stats for task {task_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "/indexing-tasks/validate-ownership",
    response_model=ValidateTaskOwnershipResponse,
    responses={
        200: {"description": "Validation result"},
        400: {"model": ErrorResponse, "description": "Invalid request"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def validate_task_ownership(
    request: ValidateTaskOwnershipRequest,
):
    """
    Validate if a task belongs to a specific user.

    Checks whether the provided task_id and user_id combination is valid,
    i.e., whether the task was created by the specified user.

    Args:
        request: Validation request with task_id and user_id

    Returns:
        Validation result indicating if the combination is valid
    """
    try:
        result = await indexing_task_service.validate_task_ownership(
            task_id=request.task_id,
            user_id=request.user_id,
        )

        return ValidateTaskOwnershipResponse(**result)

    except ValueError as e:
        logger.warning(f"Invalid validation request: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception(f"Error validating task ownership: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")
