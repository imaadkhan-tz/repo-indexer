"""
API routes for user settings.
"""
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from .schemas import (
    UserSettingsResponse,
    UpdateUserSettingsRequest,
    ErrorResponse,
)
from ...services import user_settings_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["User Settings"])


def _build_settings_response(settings, masked_token: Optional[str] = None) -> UserSettingsResponse:
    """Build a UserSettingsResponse from a UserSettings entity."""
    return UserSettingsResponse(
        id=settings.id,
        user_id=settings.user_id,
        has_global_token=settings.has_global_token,
        global_token_masked=masked_token,
        default_branch_preference=settings.default_branch_preference,
        created_on=settings.created_on,
        modified_on=settings.modified_on,
    )


@router.get(
    "/settings",
    response_model=UserSettingsResponse,
    responses={
        200: {"description": "User settings"},
        400: {"model": ErrorResponse, "description": "Invalid request"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def get_user_settings(
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Get user settings.

    Creates default settings if not exists.

    Args:
        user_id: User identifier

    Returns:
        User settings
    """
    try:
        settings = await user_settings_service.get_or_create(user_id)

        # Get masked token if exists
        masked_token = None
        if settings.has_global_token:
            decrypted = await user_settings_service.get_decrypted_global_token(user_id)
            if decrypted:
                masked_token = user_settings_service.get_token_last_4(user_id, decrypted)

        return _build_settings_response(settings, masked_token)

    except Exception as e:
        logger.exception(f"Error getting user settings for {user_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.put(
    "/settings",
    response_model=UserSettingsResponse,
    responses={
        200: {"description": "Updated user settings"},
        400: {"model": ErrorResponse, "description": "Invalid request or token"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def update_user_settings(
    request: UpdateUserSettingsRequest,
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Update user settings.

    Can update global GitHub token and default branch preference.

    Args:
        request: Update request
        user_id: User identifier

    Returns:
        Updated user settings
    """
    try:
        settings = await user_settings_service.update_settings(
            user_id=user_id,
            default_branch_preference=request.default_branch_preference,
            global_github_token=request.global_github_token,
            validate_token=request.validate_token,
        )

        # Get masked token if exists
        masked_token = None
        if settings.has_global_token:
            decrypted = await user_settings_service.get_decrypted_global_token(user_id)
            if decrypted:
                masked_token = user_settings_service.get_token_last_4(user_id, decrypted)

        logger.info(f"Updated settings for user {user_id}")
        return _build_settings_response(settings, masked_token)

    except ValueError as e:
        logger.warning(f"Invalid request for user {user_id}: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception(f"Error updating user settings for {user_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")


@router.delete(
    "/settings/token",
    status_code=204,
    responses={
        204: {"description": "Token cleared"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    }
)
async def clear_global_token(
    user_id: str = Query(..., min_length=1, max_length=255, description="User ID"),
):
    """
    Clear global GitHub token.

    Args:
        user_id: User identifier
    """
    try:
        await user_settings_service.clear_global_token(user_id)
        logger.info(f"Cleared global token for user {user_id}")

    except Exception as e:
        logger.exception(f"Error clearing token for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred. Please try again or contact support.")
