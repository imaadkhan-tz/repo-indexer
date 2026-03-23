"""
API routes for workspaces.
"""
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Path

from .schemas import (
    CreateWorkspaceRequest,
    UpdateWorkspaceRequest,
    AddRepositoryRequest,
    WorkspaceResponse,
    WorkspaceListResponse,
    WorkspaceRepositoryResponse,
    WorkspaceRepositoriesResponse,
    ErrorResponse,
)
from ...services import workspace_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


async def _build_workspace_response(workspace, user_id: str) -> WorkspaceResponse:
    """Build a WorkspaceResponse from a Workspace entity."""
    repo_count = await workspace_service.get_repository_count(user_id, workspace.id)

    return WorkspaceResponse(
        id=workspace.id,
        user_id=workspace.user_id,
        name=workspace.name,
        description=workspace.description,
        color=workspace.color,
        has_override_token=workspace.has_override_token,
        repository_count=repo_count,
        created_on=workspace.created_on,
        modified_on=workspace.modified_on,
    )


@router.get(
    "",
    response_model=WorkspaceListResponse,
    responses={
        200: {"description": "List of workspaces"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def list_workspaces(
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    search: Optional[str] = Query(None, description="Search in name/description"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(50, ge=1, le=100, description="Items per page"),
):
    """
    List workspaces for a user.

    Args:
        user_id: User identifier
        search: Optional search query
        page: Page number (1-indexed)
        limit: Items per page

    Returns:
        Paginated list of workspaces
    """
    try:
        workspaces, total = await workspace_service.list_workspaces(
            user_id=user_id,
            search=search,
            page=page,
            limit=limit,
        )

        workspace_responses = []
        for w in workspaces:
            workspace_responses.append(await _build_workspace_response(w, user_id))

        return WorkspaceListResponse(
            workspaces=workspace_responses,
            total=total,
            page=page,
            limit=limit,
        )

    except Exception as e:
        logger.exception(f"Error listing workspaces for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=201,
    responses={
        201: {"description": "Workspace created"},
        400: {"model": ErrorResponse, "description": "Invalid request or workspace exists"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def create_workspace(
    request: CreateWorkspaceRequest,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Create a new workspace.

    Args:
        request: Workspace creation request
        user_id: User identifier

    Returns:
        Created workspace
    """
    try:
        workspace = await workspace_service.create_workspace(
            user_id=user_id,
            name=request.name,
            description=request.description,
            color=request.color,
            override_token=request.override_token,
        )

        logger.info(f"Created workspace {workspace.id} for user {user_id}")
        return await _build_workspace_response(workspace, user_id)

    except ValueError as e:
        logger.warning(f"Invalid request: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception(f"Error creating workspace: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    responses={
        200: {"description": "Workspace details"},
        404: {"model": ErrorResponse, "description": "Workspace not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def get_workspace(
    workspace_id: UUID = Path(..., description="Workspace UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Get a workspace by ID.

    Args:
        workspace_id: Workspace UUID
        user_id: User identifier

    Returns:
        Workspace details
    """
    try:
        workspace = await workspace_service.get_workspace(user_id, workspace_id)

        if not workspace:
            raise HTTPException(status_code=404, detail="Workspace not found")

        return await _build_workspace_response(workspace, user_id)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting workspace {workspace_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.put(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    responses={
        200: {"description": "Workspace updated"},
        400: {"model": ErrorResponse, "description": "Invalid request or name conflict"},
        404: {"model": ErrorResponse, "description": "Workspace not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def update_workspace(
    workspace_id: UUID = Path(..., description="Workspace UUID"),
    request: UpdateWorkspaceRequest = None,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Update a workspace.

    Args:
        workspace_id: Workspace UUID
        request: Update request
        user_id: User identifier

    Returns:
        Updated workspace
    """
    try:
        workspace = await workspace_service.update_workspace(
            user_id=user_id,
            workspace_id=workspace_id,
            name=request.name if request else None,
            description=request.description if request else None,
            color=request.color if request else None,
            override_token=request.override_token if request else None,
        )

        logger.info(f"Updated workspace {workspace_id} for user {user_id}")
        return await _build_workspace_response(workspace, user_id)

    except ValueError as e:
        if "not found" in str(e).lower():
            raise HTTPException(status_code=404, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception(f"Error updating workspace {workspace_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.delete(
    "/{workspace_id}",
    status_code=204,
    responses={
        204: {"description": "Workspace deleted"},
        404: {"model": ErrorResponse, "description": "Workspace not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def delete_workspace(
    workspace_id: UUID = Path(..., description="Workspace UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Delete a workspace (soft delete).

    Removes workspace and all repository memberships.
    Does not delete the repositories themselves.

    Args:
        workspace_id: Workspace UUID
        user_id: User identifier
    """
    try:
        success = await workspace_service.delete_workspace(user_id, workspace_id)

        if not success:
            raise HTTPException(status_code=404, detail="Workspace not found")

        logger.info(f"Deleted workspace {workspace_id} for user {user_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error deleting workspace {workspace_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{workspace_id}/repositories",
    response_model=WorkspaceRepositoriesResponse,
    responses={
        200: {"description": "Repositories in workspace"},
        404: {"model": ErrorResponse, "description": "Workspace not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def list_workspace_repositories(
    workspace_id: UUID = Path(..., description="Workspace UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(50, ge=1, le=100, description="Items per page"),
):
    """
    List repositories in a workspace.

    Args:
        workspace_id: Workspace UUID
        user_id: User identifier
        page: Page number
        limit: Items per page

    Returns:
        Paginated list of repositories
    """
    try:
        repositories, total = await workspace_service.list_repositories_in_workspace(
            user_id=user_id,
            workspace_id=workspace_id,
            page=page,
            limit=limit,
        )

        # Note: added_at is on WorkspaceRepository, not Repository
        # For simplicity, we'll use modified_on as a proxy
        repo_responses = [
            WorkspaceRepositoryResponse(
                id=r.id,
                name=r.name,
                full_name=r.full_name,
                url=r.url,
                description=r.description,
                default_branch=r.default_branch,
                is_private=r.is_private,
                language=r.language,
                source_type=r.source_type,
                added_at=r.modified_on,  # Approximation
            )
            for r in repositories
        ]

        return WorkspaceRepositoriesResponse(
            workspace_id=workspace_id,
            repositories=repo_responses,
            total=total,
            page=page,
            limit=limit,
        )

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error listing repositories for workspace {workspace_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "/{workspace_id}/repositories",
    status_code=201,
    responses={
        201: {"description": "Repository added to workspace"},
        400: {"model": ErrorResponse, "description": "Already in workspace"},
        404: {"model": ErrorResponse, "description": "Workspace or repository not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def add_repository_to_workspace(
    workspace_id: UUID = Path(..., description="Workspace UUID"),
    request: AddRepositoryRequest = None,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Add a repository to a workspace.

    Args:
        workspace_id: Workspace UUID
        request: Contains repository_id
        user_id: User identifier

    Returns:
        Success message
    """
    try:
        if not request:
            raise HTTPException(status_code=400, detail="Request body required")

        await workspace_service.add_repository_to_workspace(
            user_id=user_id,
            workspace_id=workspace_id,
            repository_id=request.repository_id,
        )

        logger.info(f"Added repository {request.repository_id} to workspace {workspace_id}")
        return {"message": "Repository added to workspace"}

    except ValueError as e:
        error_msg = str(e).lower()
        if "not found" in error_msg:
            raise HTTPException(status_code=404, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error adding repository to workspace {workspace_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.delete(
    "/{workspace_id}/repositories/{repository_id}",
    status_code=204,
    responses={
        204: {"description": "Repository removed from workspace"},
        404: {"model": ErrorResponse, "description": "Not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def remove_repository_from_workspace(
    workspace_id: UUID = Path(..., description="Workspace UUID"),
    repository_id: UUID = Path(..., description="Repository UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Remove a repository from a workspace.

    Args:
        workspace_id: Workspace UUID
        repository_id: Repository UUID
        user_id: User identifier
    """
    try:
        success = await workspace_service.remove_repository_from_workspace(
            user_id=user_id,
            workspace_id=workspace_id,
            repository_id=repository_id,
        )

        if not success:
            raise HTTPException(status_code=404, detail="Repository not found in workspace")

        logger.info(f"Removed repository {repository_id} from workspace {workspace_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error removing repository from workspace {workspace_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")
