"""
Standalone worker entrypoint — runs IndexingWorker without FastAPI/uvicorn.

Usage:
    python worker_main.py

Environment:
    Same env vars as main.py. Key ones:
    - DATABASE_URL: PostgreSQL connection
    - NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD: Neo4j connection
    - QDRANT_HOST, QDRANT_PORT: Qdrant connection
    - MAX_CONCURRENT_TASKS: Number of parallel pipelines (Phase 3)
    - WORKER_POLL_INTERVAL_SECONDS: Seconds between polls (default: 5)
"""
import asyncio
import logging
import signal

from src.utils.logging_utils import configure_logging
from src.utils.settings import settings
from src.db.context import DbContext
from src.core.service_registry import ServiceRegistry
from src.utils.encryption import token_encryption
from src.workers import IndexingWorker
from src.workers.health_server import WorkerHealthServer

logger = logging.getLogger(__name__)


async def main():
    configure_logging()
    logger.info("Starting standalone worker process...")

    # Initialize in same order as app.py lifespan
    logger.info("Initializing language support...")
    from src.languages import python, csharp, java
    logger.info("Language support initialized")

    # Initialize token encryption (needed for decrypting GitHub tokens during clone)
    if settings.token_encryption_key:
        token_encryption.initialize(settings.token_encryption_key)
        logger.info("Token encryption initialized")

    logger.info("Initializing shared services...")
    ServiceRegistry.initialize()
    logger.info("Shared services initialized")

    logger.info("Initializing database connection...")
    DbContext.initialize()
    logger.info("Database connection initialized")

    worker = IndexingWorker()

    # Start health server for container orchestration probes
    health_server = WorkerHealthServer(worker, port=settings.worker_health_port)
    await health_server.start()
    worker.set_on_poll_callback(health_server.record_poll)

    # Graceful shutdown on SIGTERM/SIGINT
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(shutdown(worker)))

    try:
        await worker.start()
    finally:
        await health_server.stop()
        logger.info("Shutting down shared services...")
        ServiceRegistry.shutdown()
        logger.info("Closing database connections...")
        await DbContext.dispose_engine()
        logger.info("Worker process stopped")


async def shutdown(worker: IndexingWorker):
    """Signal handler — trigger graceful worker shutdown."""
    logger.info("Received shutdown signal")
    await worker.stop()


if __name__ == "__main__":
    asyncio.run(main())
