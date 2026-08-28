"""Request logging middleware for the Indexer Service."""

import logging
import time
import uuid
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)


class RequestLoggerMiddleware(BaseHTTPMiddleware):
    """Middleware to log all incoming requests and their responses."""

    def __init__(self, app: ASGIApp, exclude_paths: list[str] | None = None):
        super().__init__(app)
        self.exclude_paths = exclude_paths or ["/health", "/docs", "/openapi.json", "/redoc"]

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        """Process the request and log details."""
        # Skip logging for excluded paths
        if any(request.url.path.startswith(path) for path in self.exclude_paths):
            return await call_next(request)

        # Generate request ID
        request_id = uuid.uuid4().hex[:16]
        
        # Log request
        logger.info(
            "[%s] --> %s %s | Client: %s",
            request_id,
            request.method,
            request.url.path,
            request.client.host if request.client else "unknown",
        )

        # Process request and measure time
        start_time = time.perf_counter()
        
        try:
            response = await call_next(request)
            process_time = (time.perf_counter() - start_time) * 1000  # Convert to ms

            # Log response
            logger.info(
                "[%s] <-- %s %s | Status: %d | Time: %.2fms",
                request_id,
                request.method,
                request.url.path,
                response.status_code,
                process_time,
            )

            # Add custom headers
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Process-Time"] = f"{process_time:.2f}ms"

            return response

        except Exception as e:
            process_time = (time.perf_counter() - start_time) * 1000
            logger.error(
                "[%s] <-- %s %s | Error: %s | Time: %.2fms",
                request_id,
                request.method,
                request.url.path,
                str(e),
                process_time,
            )
            raise
