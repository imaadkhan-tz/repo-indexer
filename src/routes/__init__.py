"""
Routes package.
"""
from fastapi import FastAPI

from .indexing import indexing_router

__all__ = ["indexing_router", "register_routes"]


def register_routes(app: FastAPI) -> None:
    """Register all routes with the FastAPI application."""
    app.include_router(indexing_router, prefix="/api/v1")
