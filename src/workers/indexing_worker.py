"""
Background worker for processing indexing tasks.

Polls the database for pending tasks and processes them
using the IndexingPipeline. Supports M concurrent tasks
via asyncio.Semaphore.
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
    - Supports M concurrent pipelines via asyncio.Semaphore
    - Safe multi-worker support via FOR UPDATE SKIP LOCKED
    - Handles graceful shutdown with drain of in-flight tasks
    - Automatic task unlocking on failure
    - Stale clone and lock cleanup on startup
    - Configurable polling interval
    """

    def __init__(
        self,
        worker_id: Optional[str] = None,
        poll_interval: Optional[int] = None,
    ):
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.poll_interval = poll_interval or settings.worker_poll_interval_seconds
        self._running = False
        self._shutdown_event = asyncio.Event()
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_tasks)
        self._active_tasks: set[asyncio.Task] = set()
        self._on_poll_callback = None

    async def start(self) -> None:
        """Start the worker loop."""
        if not settings.worker_enabled:
            logger.info("Worker is disabled by configuration")
            return

        self._running = True
        logger.info(
            f"Starting indexing worker: {self.worker_id} "
            f"(max_concurrent={settings.max_concurrent_tasks})"
        )
        logger.info(f"Poll interval: {self.poll_interval} seconds")

        # Startup cleanup
        await self._cleanup_stale_clones()
        stale_count = await indexing_task_service.cleanup_stale_locks()
        if stale_count:
            logger.info(f"Released {stale_count} stale task locks")
        orphan_count = await indexing_task_service.recover_orphaned_tasks()
        if orphan_count:
            logger.info(f"Recovered {orphan_count} orphaned tasks back to PENDING")

        while self._running:
            try:
                if self._shutdown_event.is_set():
                    break

                # Check if we have capacity before polling
                if self._semaphore.locked():
                    await asyncio.sleep(1)
                    if self._on_poll_callback:
                        self._on_poll_callback()
                    continue

                # Acquire a slot
                await self._semaphore.acquire()

                # Poll for a task
                task = await indexing_task_service.get_next_pending_task(self.worker_id)

                if task:
                    logger.info(
                        f"Processing task {task.id}: {task.repo_url} "
                        f"(active: {len(self._active_tasks) + 1}/{settings.max_concurrent_tasks})"
                    )
                    t = asyncio.create_task(
                        self._process_task(task),
                        name=f"pipeline-{task.id}",
                    )
                    self._active_tasks.add(t)
                    t.add_done_callback(self._active_tasks.discard)
                else:
                    # No task available — release the slot
                    self._semaphore.release()
                    try:
                        await asyncio.wait_for(
                            self._shutdown_event.wait(),
                            timeout=self.poll_interval,
                        )
                    except asyncio.TimeoutError:
                        pass

                if self._on_poll_callback:
                    self._on_poll_callback()

            except asyncio.CancelledError:
                logger.info("Worker cancelled")
                break
            except Exception as e:
                logger.exception(f"Worker error: {e}")
                try:
                    self._semaphore.release()
                except ValueError:
                    pass
                await asyncio.sleep(self.poll_interval)

        # Wait for in-flight tasks to complete
        await self._drain_active_tasks()
        logger.info(f"Worker {self.worker_id} stopped")

    async def _process_task(self, task) -> None:
        """
        Run a single pipeline. Semaphore already acquired by start().
        Releases semaphore when done regardless of outcome.
        """
        try:
            pipeline = IndexingPipeline(task.id)
            success = await pipeline.run()

            if success:
                logger.info(f"Task {task.id} completed successfully")
            else:
                logger.warning(f"Task {task.id} failed")

        except Exception as e:
            logger.exception(f"Unexpected error processing task {task.id}: {e}")
            await indexing_task_service.update_task_status(
                task.id,
                IndexingTaskStatus.FAILED,
                error_message=f"Worker error: {str(e)}",
                error_step="WORKER_ERROR",
            )
        finally:
            await indexing_task_service.unlock_task(task.id)
            self._semaphore.release()

    async def _drain_active_tasks(self) -> None:
        """Wait for all in-flight pipelines to finish during shutdown."""
        if not self._active_tasks:
            return

        logger.info(f"Waiting for {len(self._active_tasks)} active tasks to complete...")
        done, pending = await asyncio.wait(self._active_tasks, timeout=300)

        if pending:
            logger.warning(
                f"{len(pending)} tasks did not finish within 5-minute timeout, cancelling..."
            )
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

        logger.info("All active tasks drained")

    def set_on_poll_callback(self, callback):
        """Set callback to be called after each poll cycle (for health monitoring)."""
        self._on_poll_callback = callback

    async def stop(self) -> None:
        """
        Stop the worker gracefully.

        Sets the shutdown signal. In-flight tasks will be drained by start().
        """
        logger.info(f"Stopping worker {self.worker_id}...")
        self._running = False
        self._shutdown_event.set()

        if self._active_tasks:
            logger.info(
                f"Worker {self.worker_id} has {len(self._active_tasks)} in-flight tasks. "
                f"Will complete before stopping."
            )

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def current_task(self) -> Optional[str]:
        """Get ID of a currently processing task (first active, for backward compat)."""
        for t in self._active_tasks:
            return t.get_name().replace("pipeline-", "")
        return None

    async def _cleanup_stale_clones(self) -> None:
        """Remove clone directories older than git_clone_timeout_seconds."""
        from pathlib import Path
        import shutil
        import time

        clone_dir = Path(settings.git_clone_temp_dir)
        if not clone_dir.exists():
            return

        threshold = settings.git_clone_timeout_seconds
        now = time.time()
        cleaned = 0

        for entry in clone_dir.iterdir():
            if entry.is_dir():
                try:
                    age = now - entry.stat().st_mtime
                    if age > threshold:
                        shutil.rmtree(entry)
                        cleaned += 1
                except Exception as e:
                    logger.warning(f"Failed to clean stale clone {entry}: {e}")

        if cleaned:
            logger.info(f"Cleaned {cleaned} stale clone directories from {clone_dir}")


class WorkerManager:
    """
    Manages the lifecycle of indexing workers within the FastAPI process.
    """

    def __init__(self):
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
        await self._worker.stop()

        if self._worker_task:
            try:
                # Allow enough time for drain (5 min) + buffer
                await asyncio.wait_for(self._worker_task, timeout=330.0)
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
        return self._worker


# Global worker manager instance
worker_manager = WorkerManager()
