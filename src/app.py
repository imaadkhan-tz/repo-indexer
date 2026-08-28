"""Main FastAPI application module for the Indexer Service."""
import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse

from src.__version__ import __version__
from src.db import DbContext
from src.exceptions import register_exception_handlers
from src.middlewares import RequestLoggerMiddleware
from src.routes import register_routes
from src.utils.logging_utils import configure_logging
from src.utils.settings import settings
from src.workers import IndexingWorker

logger = logging.getLogger(__name__)

# Global worker instance
_indexing_worker: IndexingWorker | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Application lifespan context manager.
    
    Handles startup and shutdown of:
    - Database connection pool
    - Background indexing worker
    """
    global _indexing_worker
    
    # Configure logging
    configure_logging()
    logger.info(f"Starting Indexer Service v{__version__}...")
    
    # Initialize token encryption (needed by API for GitHub token handling)
    from src.utils.encryption import token_encryption
    if settings.token_encryption_key:
        token_encryption.initialize(settings.token_encryption_key)
        logger.info("Token encryption initialized")

    if settings.load_services:
        # Initialize language modules (registers analyzers and detectors)
        logger.info("Initializing language support...")
        from src.languages import python, csharp, java
        logger.info("Language support initialized")

        # Initialize shared services (embedder, storage clients)
        logger.info("Initializing shared services...")
        from src.core.service_registry import ServiceRegistry
        ServiceRegistry.initialize()
        logger.info("Shared services initialized")
    else:
        logger.info("Skipping language support and shared services (LOAD_SERVICES=false)")
    
    # Initialize database context
    logger.info("Initializing database connection...")
    DbContext.initialize()
    logger.info("Database connection initialized")
    
    # Start background worker (only if enabled — disabled on API-only containers)
    if settings.worker_enabled:
        logger.info("Starting background indexing worker...")
        _indexing_worker = IndexingWorker()
        asyncio.create_task(_indexing_worker.start())
        logger.info("Background indexing worker started")
    else:
        logger.info("Background worker disabled (WORKER_ENABLED=false)")
    
    logger.info("Indexer Service started successfully")
    
    yield
    
    # Shutdown
    logger.info(f"Shutting down Indexer Service v{__version__}...")
    
    # Stop background worker
    if _indexing_worker:
        logger.info("Stopping background indexing worker...")
        await _indexing_worker.stop()
        logger.info("Background indexing worker stopped")
    
    # Shutdown shared services
    if settings.load_services:
        logger.info("Shutting down shared services...")
        from src.core.service_registry import ServiceRegistry
        ServiceRegistry.shutdown()
        logger.info("Shared services shut down")
    
    # Close database connections
    logger.info("Closing database connections...")
    await DbContext.dispose_engine()
    logger.info("Database connections closed")
    
    logger.info("Indexer Service shutdown complete")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Code Indexer Service",
        description="A service for indexing code repositories with graph and vector storage",
        version=__version__,
        default_response_class=ORJSONResponse,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    
    # Add CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    
    # Add request logger middleware
    app.add_middleware(RequestLoggerMiddleware)
    
    # Register exception handlers
    register_exception_handlers(app)
    
    # Register routes
    register_routes(app)
    
    # Health check endpoint
    @app.get("/health", tags=["Health"])
    async def health_check():
        """Health check endpoint for load balancers and orchestrators."""
        return {
            "status": "healthy",
            "service": "indexer-service",
            "version": __version__,
        }
    
    # Worker status endpoint
    @app.get("/worker/status", tags=["Worker"])
    async def worker_status():
        """Get the status of the background indexing worker."""
        if _indexing_worker:
            return {
                "running": _indexing_worker.is_running,
                "message": "Worker is running" if _indexing_worker.is_running else "Worker is stopped",
            }
        return {
            "running": False,
            "message": "Worker disabled on this container (WORKER_ENABLED=false)",
        }
    
    return app


# Create the application instance
app = create_app()


