"""
Routes package.
"""
from fastapi import FastAPI

from .indexing import indexing_router
from .user_settings import user_settings_router
from .repositories import repository_router
from .github_sources import github_source_router
from .workspaces import workspace_router

__all__ = [
    "indexing_router",
    "user_settings_router",
    "repository_router",
    "github_source_router",
    "workspace_router",
    "register_routes",
]


def register_routes(app: FastAPI) -> None:
    """Register all routes with the FastAPI application."""
    app.include_router(indexing_router, prefix="/api/v1")
    app.include_router(user_settings_router, prefix="/api/v1")
    app.include_router(repository_router, prefix="/api/v1")
    app.include_router(github_source_router, prefix="/api/v1")
    app.include_router(workspace_router, prefix="/api/v1")
