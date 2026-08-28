"""Global exception handlers for the Indexer Service."""

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.responses import ORJSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError, TimeoutError as SATimeoutError

logger = logging.getLogger(__name__)


class IndexingServiceError(Exception):
    """Base exception for indexing service errors."""

    def __init__(self, message: str, status_code: int = 500, details: dict | None = None):
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        super().__init__(self.message)


class TaskNotFoundError(IndexingServiceError):
    """Raised when an indexing task is not found."""

    def __init__(self, task_id: str):
        super().__init__(
            message=f"Indexing task with ID '{task_id}' not found",
            status_code=404,
            details={"task_id": task_id},
        )


class TaskAlreadyExistsError(IndexingServiceError):
    """Raised when attempting to create a duplicate task."""

    def __init__(self, repo_name: str, branch: str):
        super().__init__(
            message=f"Active indexing task already exists for '{repo_name}' on branch '{branch}'",
            status_code=409,
            details={"repo_name": repo_name, "branch": branch},
        )


class TaskNotRetryableError(IndexingServiceError):
    """Raised when attempting to retry a non-failed task."""

    def __init__(self, task_id: str, current_status: str):
        super().__init__(
            message=f"Task '{task_id}' cannot be retried. Current status: {current_status}",
            status_code=400,
            details={"task_id": task_id, "current_status": current_status},
        )


class GitOperationError(IndexingServiceError):
    """Raised when a git operation fails."""

    def __init__(self, operation: str, details: str):
        super().__init__(
            message=f"Git operation '{operation}' failed: {details}",
            status_code=500,
            details={"operation": operation, "error": details},
        )


class ParsingError(IndexingServiceError):
    """Raised when code parsing fails."""

    def __init__(self, file_path: str, error: str):
        super().__init__(
            message=f"Failed to parse file '{file_path}': {error}",
            status_code=500,
            details={"file_path": file_path, "error": error},
        )


class StorageSyncError(IndexingServiceError):
    """Raised when syncing to external storage fails."""

    def __init__(self, storage_type: str, error: str):
        super().__init__(
            message=f"Failed to sync to {storage_type}: {error}",
            status_code=500,
            details={"storage_type": storage_type, "error": error},
        )


def _create_error_response(
    status_code: int,
    error_type: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> ORJSONResponse:
    """Create a standardized error response."""
    content = {
        "success": False,
        "error": {
            "type": error_type,
            "message": message,
        },
    }
    if details:
        content["error"]["details"] = details

    return ORJSONResponse(status_code=status_code, content=content)


async def indexing_service_error_handler(
    request: Request, exc: IndexingServiceError
) -> ORJSONResponse:
    """Handle IndexingServiceError exceptions."""
    logger.warning(
        "IndexingServiceError: %s | Path: %s | Details: %s",
        exc.message,
        request.url.path,
        exc.details,
    )
    return _create_error_response(
        status_code=exc.status_code,
        error_type=exc.__class__.__name__,
        message=exc.message,
        details=exc.details,
    )


async def validation_error_handler(
    request: Request, exc: ValidationError
) -> ORJSONResponse:
    """Handle Pydantic validation errors."""
    logger.warning(
        "ValidationError: %s | Path: %s",
        str(exc),
        request.url.path,
    )
    return _create_error_response(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        error_type="ValidationError",
        message="Request validation failed",
        details={"errors": exc.errors()},
    )


async def integrity_error_handler(
    request: Request, exc: IntegrityError
) -> ORJSONResponse:
    """Handle database integrity errors."""
    logger.error(
        "IntegrityError: %s | Path: %s",
        str(exc),
        request.url.path,
        exc_info=True,
    )
    return _create_error_response(
        status_code=status.HTTP_409_CONFLICT,
        error_type="IntegrityError",
        message="Database integrity constraint violated",
    )


async def pool_timeout_handler(
    request: Request, exc: SATimeoutError
) -> ORJSONResponse:
    """Handle database connection pool timeouts (all connections in use)."""
    logger.warning(
        "DB pool exhausted: %s | Path: %s",
        str(exc),
        request.url.path,
    )
    return ORJSONResponse(
        status_code=503,
        content={
            "success": False,
            "error": {
                "type": "ServiceUnavailable",
                "message": "Service temporarily unavailable, try again shortly",
            },
        },
        headers={"Retry-After": "5"},
    )


async def sqlalchemy_error_handler(
    request: Request, exc: SQLAlchemyError
) -> ORJSONResponse:
    """Handle SQLAlchemy database errors."""
    if "too many clients" in str(exc).lower():
        logger.warning(
            "Postgres connection limit exceeded: %s | Path: %s",
            str(exc),
            request.url.path,
        )
        return ORJSONResponse(
            status_code=503,
            content={
                "success": False,
                "error": {
                    "type": "ServiceUnavailable",
                    "message": "Service temporarily unavailable, try again shortly",
                },
            },
            headers={"Retry-After": "5"},
        )

    logger.error(
        "SQLAlchemyError: %s | Path: %s",
        str(exc),
        request.url.path,
        exc_info=True,
    )
    return _create_error_response(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_type="DatabaseError",
        message="A database error occurred",
    )


async def generic_exception_handler(
    request: Request, exc: Exception
) -> ORJSONResponse:
    """Handle any unhandled exceptions."""
    logger.exception(
        "Unhandled exception: %s | Path: %s",
        str(exc),
        request.url.path,
    )
    return _create_error_response(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_type="InternalServerError",
        message="An unexpected error occurred",
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register all exception handlers with the FastAPI application."""
    app.add_exception_handler(IndexingServiceError, indexing_service_error_handler)
    app.add_exception_handler(ValidationError, validation_error_handler)
    app.add_exception_handler(IntegrityError, integrity_error_handler)
    app.add_exception_handler(SATimeoutError, pool_timeout_handler)
    app.add_exception_handler(SQLAlchemyError, sqlalchemy_error_handler)
    app.add_exception_handler(Exception, generic_exception_handler)

    logger.info("Exception handlers registered successfully")
