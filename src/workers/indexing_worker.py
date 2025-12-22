"""
Background worker for processing indexing tasks.

Polls the database for pending tasks and processes them
sequentially using the IndexingPipeline.
"""
import asyncio
import logging
import signal
import uuid
from datetime import datetime, timezone
from typing import Optional

from ..entities import IndexingTaskStatus
from ..pipeline import IndexingPipeline
from ..services import indexing_task_service
from ..utils.settings import settings

logger = logging.getLogger(__name__)


class IndexingWorker:
    """
    Background worker that processes indexing tasks.
    
    Features:
    - Polls database for pending tasks
    - Processes one task at a time (sequential processing)
    - Handles graceful shutdown
    - Automatic task unlocking on failure
    - Configurable polling interval
    """
    
    def __init__(
        self,
        worker_id: Optional[str] = None,
        poll_interval: Optional[int] = None,
    ):
        """
        Initialize the indexing worker.
        
        Args:
            worker_id: Unique identifier for this worker (auto-generated if not provided)
            poll_interval: Seconds between polling for new tasks
        """
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.poll_interval = poll_interval or settings.worker_poll_interval_seconds
        self._running = False
        self._current_task_id = None
        self._shutdown_event = asyncio.Event()
    
    async def start(self) -> None:
        """
        Start the worker loop.
        
        Runs until stop() is called or a shutdown signal is received.
        """
        if not settings.worker_enabled:
            logger.info("Worker is disabled by configuration")
            return
        
        self._running = True
        logger.info(f"Starting indexing worker: {self.worker_id}")
        logger.info(f"Poll interval: {self.poll_interval} seconds")
        
        while self._running:
            try:
                # Check for shutdown
                if self._shutdown_event.is_set():
                    break
                
                # Try to get and process a task
                task = await indexing_task_service.get_next_pending_task(self.worker_id)
                
                if task:
                    self._current_task_id = task.id
                    logger.info(f"Processing task {task.id}: {task.repo_url}")
                    
                    try:
                        # Create and run pipeline
                        pipeline = IndexingPipeline(task.id)
                        success = await pipeline.run()
                        
                        if success:
                            logger.info(f"Task {task.id} completed successfully")
                        else:
                            logger.warning(f"Task {task.id} failed")
                    
                    except Exception as e:
                        logger.exception(f"Unexpected error processing task {task.id}: {e}")
                        
                        # Mark task as failed
                        await indexing_task_service.update_task_status(
                            task.id,
                            IndexingTaskStatus.FAILED,
                            error_message=f"Worker error: {str(e)}",
                            error_step="WORKER_ERROR",
                        )
                    
                    finally:
                        # Always unlock the task
                        await indexing_task_service.unlock_task(task.id)
                        self._current_task_id = None
                
                else:
                    # No pending tasks, wait before polling again
                    try:
                        await asyncio.wait_for(
                            self._shutdown_event.wait(),
                            timeout=self.poll_interval
                        )
                    except asyncio.TimeoutError:
                        # Normal timeout, continue polling
                        pass
            
            except asyncio.CancelledError:
                logger.info("Worker cancelled")
                break
            
            except Exception as e:
                logger.exception(f"Worker error: {e}")
                # Wait before retrying
                await asyncio.sleep(self.poll_interval)
        
        logger.info(f"Worker {self.worker_id} stopped")
    
    async def stop(self) -> None:
        """
        Stop the worker gracefully.
        
        Waits for the current task to complete before stopping.
        """
        logger.info(f"Stopping worker {self.worker_id}...")
        self._running = False
        self._shutdown_event.set()
        
        # If a task is currently being processed, log it
        if self._current_task_id:
            logger.info(f"Waiting for current task {self._current_task_id} to complete...")
    
    @property
    def is_running(self) -> bool:
        """Check if the worker is running."""
        return self._running
    
    @property
    def current_task(self) -> Optional[str]:
        """Get the ID of the currently processing task."""
        return str(self._current_task_id) if self._current_task_id else None


class WorkerManager:
    """
    Manages the lifecycle of indexing workers.
    
    Provides start/stop functionality and integrates with
    the FastAPI application lifespan.
    """
    
    def __init__(self):
        """Initialize the worker manager."""
        self._worker: Optional[IndexingWorker] = None
        self._worker_task: Optional[asyncio.Task] = None
    
    async def start_worker(self) -> None:
        """Start the background worker."""
        if self._worker is not None:
            logger.warning("Worker already started")
            return
        
        self._worker = IndexingWorker()
        self._worker_task = asyncio.create_task(
            self._worker.start(),
            name="indexing_worker"
        )
        
        logger.info("Worker manager started background worker")
    
    async def stop_worker(self) -> None:
        """Stop the background worker gracefully."""
        if self._worker is None:
            return
        
        logger.info("Stopping background worker...")
        
        # Signal worker to stop
        await self._worker.stop()
        
        # Wait for worker task to complete with timeout
        if self._worker_task:
            try:
                await asyncio.wait_for(self._worker_task, timeout=30.0)
            except asyncio.TimeoutError:
                logger.warning("Worker did not stop within timeout, cancelling...")
                self._worker_task.cancel()
                try:
                    await self._worker_task
                except asyncio.CancelledError:
                    pass
        
        self._worker = None
        self._worker_task = None
        
        logger.info("Worker manager stopped")
    
    @property
    def worker(self) -> Optional[IndexingWorker]:
        """Get the current worker instance."""
        return self._worker


# Global worker manager instance
worker_manager = WorkerManager()
