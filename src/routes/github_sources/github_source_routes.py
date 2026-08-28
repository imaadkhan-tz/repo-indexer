"""
API routes for GitHub sources (organizations and user accounts).
"""
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Path, Header

from .schemas import (
    DiscoverSourcesRequest,
    DiscoverSourcesResponse,
    DiscoveredUserSource,
    DiscoveredOrgSource,
    AddSourceRequest,
    UpdateSourceRequest,
    SyncRepositoriesRequest,
    GitHubSourceResponse,
    GitHubSourceListResponse,
    SyncResultResponse,
    ErrorResponse,
)
from ...services import github_source_service, user_settings_service
from ...services.github_api_client import GitHubAPIError
from ...entities import GitHubSourceType

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/github-sources", tags=["GitHub Sources"])


def _build_source_response(source) -> GitHubSourceResponse:
    """Build a GitHubSourceResponse from a GitHubSource entity."""
    return GitHubSourceResponse(
        id=source.id,
        user_id=source.user_id,
        source_type=source.source_type,
        github_id=source.github_id,
        name=source.name,
        login=source.login,
        avatar_url=source.avatar_url,
        html_url=source.html_url,
        description=source.description,
        has_override_token=source.has_override_token,
        last_synced_at=source.last_synced_at,
        sync_status=source.sync_status,
        sync_error=source.sync_error,
        repo_count=source.repo_count,
        created_on=source.created_on,
        modified_on=source.modified_on,
    )


@router.post(
    "/discover",
    response_model=DiscoverSourcesResponse,
    responses={
        200: {"description": "Discovered GitHub sources"},
        400: {"model": ErrorResponse, "description": "No token available"},
        401: {"model": ErrorResponse, "description": "Invalid GitHub token"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def discover_sources(
    request: DiscoverSourcesRequest = None,
    user_id: Optional[str] = Query(None, min_length=1, max_length=255, description="User ID (required if no token in body)"),
):
    """
    Discover available GitHub sources using a token.

    Returns the authenticated user and their organizations.

    Token resolution:
    1. Token from request body (if provided)
    2. Global token from user settings (if user_id provided)

    Args:
        request: Optional request with github_token
        user_id: User ID to look up global token

    Returns:
        User and organization sources
    """
    try:
        # Resolve token
        token = None

        # 1. Try request body token
        if request and request.github_token:
            token = request.github_token

        # 2. Try global token from user settings
        if not token and user_id:
            token = await user_settings_service.get_decrypted_global_token(user_id)

        if not token:
            raise HTTPException(
                status_code=400,
                detail="No GitHub token available. Provide token in request body or configure global token in user settings."
            )

        result = await github_source_service.discover_sources(token)

        return DiscoverSourcesResponse(
            user=DiscoveredUserSource(**result["user"]),
            organizations=[DiscoveredOrgSource(**org) for org in result["organizations"]],
        )

    except HTTPException:
        raise
    except GitHubAPIError as e:
        if e.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid GitHub token")
        raise HTTPException(status_code=500, detail=f"GitHub API error: {e.message}")
    except Exception as e:
        logger.exception(f"Error discovering sources: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "",
    response_model=GitHubSourceListResponse,
    responses={
        200: {"description": "List of GitHub sources"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def list_sources(
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    source_type: Optional[str] = Query(None, description="Filter by source type: organization | user"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(50, ge=1, le=100, description="Items per page"),
):
    """
    List GitHub sources for a user.

    Args:
        user_id: User identifier
        source_type: Filter by type
        page: Page number (1-indexed)
        limit: Items per page

    Returns:
        Paginated list of sources
    """
    try:
        # Parse source type
        source_type_enum = None
        if source_type:
            try:
                source_type_enum = GitHubSourceType(source_type)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Invalid source_type: {source_type}")

        sources, total = await github_source_service.list_sources(
            user_id=user_id,
            source_type=source_type_enum,
            page=page,
            limit=limit,
        )

        return GitHubSourceListResponse(
            sources=[_build_source_response(s) for s in sources],
            total=total,
            page=page,
            limit=limit,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error listing sources for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "",
    response_model=GitHubSourceResponse,
    status_code=201,
    responses={
        201: {"description": "Source created"},
        400: {"model": ErrorResponse, "description": "Invalid request or source exists"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def add_source(
    request: AddSourceRequest,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Add a GitHub source for a user.

    Use /discover first to get available sources.

    Args:
        request: Source details
        user_id: User identifier

    Returns:
        Created source
    """
    try:
        # Parse source type
        try:
            source_type = GitHubSourceType(request.source_type)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid source_type: {request.source_type}. Must be 'organization' or 'user'"
            )

        source = await github_source_service.add_source(
            user_id=user_id,
            source_type=source_type,
            github_id=request.github_id,
            login=request.login,
            name=request.name,
            avatar_url=request.avatar_url,
            html_url=request.html_url,
            description=request.description,
            override_token=request.override_token,
        )

        logger.info(f"Added GitHub source {source.id} ({request.login}) for user {user_id}")
        return _build_source_response(source)

    except ValueError as e:
        logger.warning(f"Invalid request: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error adding source: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{source_id}",
    response_model=GitHubSourceResponse,
    responses={
        200: {"description": "Source details"},
        404: {"model": ErrorResponse, "description": "Source not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def get_source(
    source_id: UUID = Path(..., description="Source UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Get a GitHub source by ID.

    Args:
        source_id: Source UUID
        user_id: User identifier

    Returns:
        Source details
    """
    try:
        source = await github_source_service.get_source(user_id, source_id)

        if not source:
            raise HTTPException(status_code=404, detail="GitHub source not found")

        return _build_source_response(source)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error getting source {source_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.put(
    "/{source_id}",
    response_model=GitHubSourceResponse,
    responses={
        200: {"description": "Source updated"},
        404: {"model": ErrorResponse, "description": "Source not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def update_source(
    source_id: UUID = Path(..., description="Source UUID"),
    request: UpdateSourceRequest = None,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Update a GitHub source.

    Args:
        source_id: Source UUID
        request: Update request
        user_id: User identifier

    Returns:
        Updated source
    """
    try:
        source = await github_source_service.update_source(
            user_id=user_id,
            source_id=source_id,
            name=request.name if request else None,
            override_token=request.override_token if request else None,
        )

        logger.info(f"Updated GitHub source {source_id} for user {user_id}")
        return _build_source_response(source)

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.exception(f"Error updating source {source_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.delete(
    "/{source_id}",
    status_code=204,
    responses={
        204: {"description": "Source deleted"},
        404: {"model": ErrorResponse, "description": "Source not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def delete_source(
    source_id: UUID = Path(..., description="Source UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    delete_repositories: bool = Query(False, description="Also delete associated repositories"),
):
    """
    Delete a GitHub source (soft delete).

    Args:
        source_id: Source UUID
        user_id: User identifier
        delete_repositories: Also delete associated repositories
    """
    try:
        success = await github_source_service.delete_source(
            user_id=user_id,
            source_id=source_id,
            delete_repositories=delete_repositories,
        )

        if not success:
            raise HTTPException(status_code=404, detail="GitHub source not found")

        logger.info(f"Deleted GitHub source {source_id} for user {user_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error deleting source {source_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.post(
    "/{source_id}/sync",
    response_model=SyncResultResponse,
    responses={
        200: {"description": "Sync completed"},
        400: {"model": ErrorResponse, "description": "No token available"},
        404: {"model": ErrorResponse, "description": "Source not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def sync_repositories(
    source_id: UUID = Path(..., description="Source UUID"),
    request: SyncRepositoriesRequest = None,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    x_github_token: Optional[str] = Header(default=None, description="Override token for this request"),
):
    """
    Sync repositories from a GitHub source.

    Fetches all repositories from the source and creates/updates
    Repository records.

    Args:
        source_id: Source UUID
        request: Optional sync request
        user_id: User identifier
        x_github_token: Optional override token

    Returns:
        Sync result with counts
    """
    try:
        # Prefer header token over request body token
        token = x_github_token or (request.github_token if request else None)

        result = await github_source_service.sync_repositories(
            user_id=user_id,
            source_id=source_id,
            github_token=token,
        )

        return SyncResultResponse(
            source_id=source_id,
            created=result["created"],
            updated=result["updated"],
            removed=result["removed"],
            total=result["total"],
        )

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except GitHubAPIError as e:
        if e.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid GitHub token")
        raise HTTPException(status_code=500, detail=f"GitHub API error: {e.message}")
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error syncing repositories for source {source_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.get(
    "/{source_id}/repositories",
    responses={
        200: {"description": "List of repositories for this source"},
        404: {"model": ErrorResponse, "description": "Source not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def list_source_repositories(
    source_id: UUID = Path(..., description="Source UUID"),
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Items per page"),
):
    """
    List repositories synced from this source.

    Args:
        source_id: Source UUID
        user_id: User identifier
        page: Page number (1-indexed)
        limit: Items per page

    Returns:
        Paginated list of repositories
    """
    from ...services import repository_service
    from ..repositories.schemas import RepositoryListResponse, RepositoryResponse

    try:
        # Verify source exists
        source = await github_source_service.get_source(user_id, source_id)
        if not source:
            raise HTTPException(status_code=404, detail="GitHub source not found")

        # List repositories for this source
        repositories, total = await repository_service.list_repositories(
            user_id=user_id,
            github_source_id=source_id,
            page=page,
            limit=limit,
        )

        # Build response
        def _build_repo_response(repo):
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

        return RepositoryListResponse(
            repositories=[_build_repo_response(r) for r in repositories],
            total=total,
            page=page,
            limit=limit,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error listing repositories for source {source_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")
