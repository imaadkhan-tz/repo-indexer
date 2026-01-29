"""
User settings routes module.
"""
from .user_settings_routes import router as user_settings_router
from .schemas import (
    UserSettingsResponse,
    UpdateUserSettingsRequest,
)

__all__ = [
    "user_settings_router",
    "UserSettingsResponse",
    "UpdateUserSettingsRequest",
]
