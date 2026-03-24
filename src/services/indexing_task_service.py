"""
Indexing Task Service - handles CRUD operations for indexing tasks.
"""
import logging
from datetime import datetime, timezone
from typing import List, Optional, Tuple, Dict, Any
from uuid import UUID

from sqlmodel import select, and_, func, desc
from sqlalchemy.exc import IntegrityError

from ..db.context import DbContext
from ..entities import (
    IndexingTask,
    IndexingTaskStatus,
    IndexingTaskFile,
    FileProcessingStatus,
    IndexingTaskNode,
    IndexingTaskEdge,
    IndexingTaskIssue,
)
from ..utils.encryption import token_encryption
from ..utils.settings import settings
from .repository_service import RepositoryService

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = {
    IndexingTaskStatus.PENDING.value,
    IndexingTaskStatus.CLONING.value,
    IndexingTaskStatus.FILE_DISCOVERY.value,
    IndexingTaskStatus.PARSING.value,
    IndexingTaskStatus.CROSS_REFERENCE.value,
    IndexingTaskStatus.ISSUE_DETECTION.value,
    IndexingTaskStatus.CLEARING_OLD_DATA.value,
    IndexingTaskStatus.SYNC_NEO4J.value,
    IndexingTaskStatus.SYNC_QDRANT.value,
    IndexingTaskStatus.CLEANUP.value,
}


class IndexingTaskService:
    """
    Service for managing indexing tasks.
    
    Handles task creation, status updates, querying, and
    coordination with the background worker.
    """

    async def count_pending_tasks(self) -> int:
        """Count the number of pending (not yet picked up) tasks globally."""
        async with DbContext.get_session_async() as session:
            query = select(func.count()).select_from(IndexingTask).where(
                IndexingTask.status == IndexingTaskStatus.PENDING.value,
                IndexingTask.is_deleted == False,
            )
            result = await session.exec(query)
            return result.one()

    async def count_pending_tasks_for_user(self, user_id: str) -> int:
        """Count pending tasks for a specific user."""
        async with DbContext.get_session_async() as session:
            query = select(func.count()).select_from(IndexingTask).where(
                IndexingTask.user_id == user_id,
                IndexingTask.status == IndexingTaskStatus.PENDING.value,
                IndexingTask.is_deleted == False,
            )
            result = await session.exec(query)
            return result.one()

    async def has_active_task(
        self,
        user_id: str,
        repo_url: str,
        branch_name: Optional[str],
        repository_id: Optional[UUID] = None,
    ) -> Optional[IndexingTask]:
        """
        Check if there's an active (PENDING or in-progress) task for the same
        user + repo + branch. Returns the active task if found, None otherwise.
        """
        async with DbContext.get_session_async() as session:
            query = (
                select(IndexingTask)
                .where(
                    IndexingTask.user_id == user_id,
                    IndexingTask.status.in_(ACTIVE_STATUSES),
                    IndexingTask.is_deleted == False,
                )
                .limit(1)
            )

            if repository_id:
                query = query.where(
                    IndexingTask.repository_id == repository_id,
                    IndexingTask.branch_name == branch_name,
                )
            else:
                url_variants = RepositoryService.url_variants(repo_url)
                query = query.where(
                    IndexingTask.repo_url.in_(url_variants),
                    IndexingTask.branch_name == branch_name,
                )

            result = await session.exec(query)
            return result.one_or_none()

    async def find_previous_completed_task(
        self,
        user_id: str,
        repo_url: str,
        branch_name: Optional[str],
        repository_id: Optional[UUID] = None,
    ) -> Optional[IndexingTask]:
        """
        Find the most recent COMPLETED task for the same user + repo + branch.
        Used as the baseline for diff-based re-indexing.

        Prefers repository_id lookup over repo_url string matching when available.
        """
        async with DbContext.get_session_async() as session:
            query = (
                select(IndexingTask)
                .where(
                    IndexingTask.user_id == user_id,
                    IndexingTask.status == IndexingTaskStatus.COMPLETED.value,
                    IndexingTask.is_deleted == False,
                )
                .order_by(IndexingTask.created_on.desc())
                .limit(1)
            )

            if repository_id:
                query = query.where(
                    IndexingTask.repository_id == repository_id,
                    IndexingTask.branch_name == branch_name,
                )
            else:
                url_variants = RepositoryService.url_variants(repo_url)
                query = query.where(
                    IndexingTask.repo_url.in_(url_variants),
                    IndexingTask.branch_name == branch_name,
                )

            result = await session.exec(query)
            return result.one_or_none()

    async def create_task(
        self,
        user_id: str,
        repo_name: str,
        repo_url: str,
        branch_name: Optional[str] = None,
        github_token: Optional[str] = None,
        repository_id: Optional[UUID] = None,
        force_full_reindex: bool = False,
    ) -> IndexingTask:
        """
        Create a new indexing task.

        Args:
            user_id: User ID who owns this task
            repo_name: Repository name
            repo_url: Repository URL
            branch_name: Optional branch name
            github_token: Optional GitHub token (will be encrypted)
            repository_id: Optional repository ID (links to Repository entity)
            force_full_reindex: Force a full re-index even if a baseline exists

        Returns:
            Created IndexingTask
        """
        # Auto-resolve repository_id from repo_url if not provided
        if not repository_id:
            from . import repository_service
            repo = await repository_service.get_repository_by_url(user_id, repo_url)
            if repo:
                repository_id = repo.id
                logger.info(
                    f"Auto-resolved repository_id={repository_id} from repo_url={repo_url}"
                )

        # Check global queue depth (backpressure)
        pending_count = await self.count_pending_tasks()
        if pending_count >= settings.max_queue_depth:
            raise ValueError(
                f"Too many pending tasks ({pending_count}). "
                f"Please try again later when the queue has drained."
            )

        # Check per-user pending limit
        user_pending = await self.count_pending_tasks_for_user(user_id)
        if user_pending >= settings.max_pending_tasks_per_user:
            raise ValueError(
                f"You have {user_pending} pending tasks. "
                f"Maximum allowed: {settings.max_pending_tasks_per_user}. "
                f"Wait for some to complete before submitting new ones."
            )

        # Check for active task
        active = await self.has_active_task(
            user_id=user_id,
            repo_url=repo_url,
            branch_name=branch_name,
            repository_id=repository_id,
        )
        if active:
            raise ValueError(
                f"An indexing task is already active for this repository/branch "
                f"(task_id={active.id}, status={active.status}). "
                f"Please wait for it to complete before requesting a new index."
            )

        async with DbContext.get_session_async() as session:
            # Encrypt token if provided
            encrypted_token = None
            if github_token:
                encrypted_token = token_encryption.encrypt(github_token)

            # Determine if this can be an incremental task
            is_incremental = False
            previous_task_id = None
            base_commit = None
            incremental_depth = 0

            if not force_full_reindex and settings.incremental_indexing_enabled:
                previous_task = await self.find_previous_completed_task(
                    user_id=user_id,
                    repo_url=repo_url,
                    branch_name=branch_name,
                    repository_id=repository_id,
                )
                if previous_task:
                    if (
                        settings.auto_full_reindex_enabled
                        and previous_task.incremental_depth >= settings.max_incremental_depth
                    ):
                        logger.info(
                            f"Incremental depth {previous_task.incremental_depth} "
                            f"reached threshold {settings.max_incremental_depth}, "
                            f"triggering automatic full re-index"
                        )
                    else:
                        is_incremental = True
                        previous_task_id = previous_task.id
                        base_commit = previous_task.commit_hash
                        incremental_depth = previous_task.incremental_depth + 1

            task = IndexingTask(
                user_id=user_id,
                repo_name=repo_name,
                repo_url=repo_url,
                branch_name=branch_name,
                github_token_encrypted=encrypted_token,
                status=IndexingTaskStatus.PENDING.value,
                repository_id=repository_id,
                is_incremental=is_incremental,
                previous_task_id=previous_task_id,
                base_commit=base_commit,
                incremental_depth=incremental_depth,
                force_full_reindex=force_full_reindex,
            )

            session.add(task)
            try:
                await session.commit()
            except IntegrityError as e:
                await session.rollback()
                if "idx_one_active_task_per_repo" in str(e):
                    raise ValueError(
                        "An indexing task is already active for this repository/branch. "
                        "Please wait for it to complete before requesting a new index."
                    )
                raise
            await session.refresh(task)

            log_msg = f"Created indexing task {task.id} for user {user_id}: {repo_url}"
            if is_incremental:
                log_msg += f" (incremental, previous={previous_task_id}, depth={incremental_depth})"
            logger.info(log_msg)
            return task

    async def get_task(self, task_id: UUID) -> Optional[IndexingTask]:
        """
        Get a task by ID.
        
        Args:
            task_id: Task UUID
            
        Returns:
            IndexingTask or None if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.id == task_id,
                    IndexingTask.is_deleted == False
                )
            )
            result = await session.exec(query)
            return result.one_or_none()

    async def list_tasks(
        self,
        user_id: Optional[str] = None,
        status: Optional[str] = None,
        repo_name: Optional[str] = None,
        repository_id: Optional[UUID] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[IndexingTask], int]:
        """
        List tasks with optional filters.

        Args:
            user_id: Filter by user ID (exact match)
            status: Filter by status
            repo_name: Filter by repo name (partial match)
            repository_id: Filter by repository ID
            limit: Maximum tasks to return
            offset: Pagination offset

        Returns:
            Tuple of (tasks list, total count)
        """
        async with DbContext.get_session_async() as session:
            # Base query
            query = select(IndexingTask).where(IndexingTask.is_deleted == False)
            count_query = select(func.count(IndexingTask.id)).where(IndexingTask.is_deleted == False)

            # Apply filters
            if user_id:
                query = query.where(IndexingTask.user_id == user_id)
                count_query = count_query.where(IndexingTask.user_id == user_id)

            if status:
                query = query.where(IndexingTask.status == status)
                count_query = count_query.where(IndexingTask.status == status)

            if repo_name:
                safe_name = repo_name.replace("%", "\\%").replace("_", "\\_")
                query = query.where(IndexingTask.repo_name.ilike(f"%{safe_name}%"))
                count_query = count_query.where(IndexingTask.repo_name.ilike(f"%{safe_name}%"))

            if repository_id:
                query = query.where(IndexingTask.repository_id == repository_id)
                count_query = count_query.where(IndexingTask.repository_id == repository_id)

            # Get total count
            count_result = await session.exec(count_query)
            total = count_result.one()

            # Apply pagination and ordering
            query = query.order_by(desc(IndexingTask.created_on))
            query = query.limit(limit).offset(offset)

            result = await session.exec(query)
            tasks = list(result.all())

            return tasks, total

    async def update_task_status(
        self,
        task_id: UUID,
        status: IndexingTaskStatus,
        current_step: Optional[str] = None,
        progress_percent: Optional[int] = None,
        error_message: Optional[str] = None,
        error_step: Optional[str] = None,
        error_details: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> Optional[IndexingTask]:
        """
        Update task status and related fields.
        
        Args:
            task_id: Task UUID
            status: New status
            current_step: Current processing step
            progress_percent: Progress percentage
            error_message: Error message if failed
            error_step: Step where error occurred
            error_details: Additional error details
            **kwargs: Additional fields to update
            
        Returns:
            Updated task or None if not found
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(IndexingTask.id == task_id)
            result = await session.exec(query)
            task = result.one_or_none()
            
            if not task:
                return None
            
            task.status = status.value
            task.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)
            
            if current_step is not None:
                task.current_step = current_step
            
            if progress_percent is not None:
                task.progress_percent = progress_percent
            
            if error_message is not None:
                task.error_message = error_message
                task.error_step = error_step
                task.error_details = error_details
            
            # Update timing
            if status == IndexingTaskStatus.CLONING and not task.started_at:
                task.started_at = datetime.now(timezone.utc).replace(tzinfo=None)
            
            if status in [IndexingTaskStatus.COMPLETED, IndexingTaskStatus.FAILED, IndexingTaskStatus.CANCELLED]:
                task.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
            
            # Update additional fields
            for key, value in kwargs.items():
                if hasattr(task, key):
                    setattr(task, key, value)
            
            session.add(task)
            await session.commit()
            await session.refresh(task)
            
            return task

    async def get_next_pending_task(self, worker_id: str) -> Optional[IndexingTask]:
        """
        Get the next pending task and lock it for processing.
        
        Uses optimistic locking to prevent multiple workers
        from picking up the same task.
        
        Args:
            worker_id: Worker identifier
            
        Returns:
            Locked task or None if no pending tasks
        """
        async with DbContext.get_session_async() as session:
            # Find oldest pending task that is not locked.
            # FOR UPDATE SKIP LOCKED ensures safe concurrent pickup by multiple workers.
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.status == IndexingTaskStatus.PENDING.value,
                    IndexingTask.is_deleted == False,
                    IndexingTask.worker_id == None
                )
            ).order_by(IndexingTask.created_on).limit(1).with_for_update(skip_locked=True)
            
            result = await session.exec(query)
            task = result.one_or_none()
            
            if not task:
                return None
            
            # Lock the task
            task.worker_id = worker_id
            task.locked_at = datetime.now(timezone.utc).replace(tzinfo=None)
            
            session.add(task)
            await session.commit()
            await session.refresh(task)
            
            logger.info(f"Worker {worker_id} locked task {task.id}")
            return task

    async def unlock_task(self, task_id: UUID) -> None:
        """
        Unlock a task after processing.
        
        Args:
            task_id: Task UUID
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(IndexingTask.id == task_id)
            result = await session.exec(query)
            task = result.one_or_none()
            
            if task:
                task.worker_id = None
                task.locked_at = None
                session.add(task)
                await session.commit()

    async def cleanup_stale_locks(self, stale_threshold_minutes: int = 30) -> int:
        """
        Release tasks that have been locked for longer than the threshold.

        These are likely orphaned — the worker that locked them crashed or
        was killed before completing.

        Returns:
            Number of tasks unlocked
        """
        from datetime import timedelta

        threshold = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=stale_threshold_minutes)

        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.worker_id != None,
                    IndexingTask.locked_at < threshold,
                    IndexingTask.status.not_in([
                        IndexingTaskStatus.COMPLETED.value,
                        IndexingTaskStatus.FAILED.value,
                        IndexingTaskStatus.CANCELLED.value,
                    ]),
                    IndexingTask.is_deleted == False,
                )
            )

            result = await session.exec(query)
            stale_tasks = list(result.all())

            if not stale_tasks:
                return 0

            for task in stale_tasks:
                logger.warning(
                    f"Releasing stale lock on task {task.id} "
                    f"(worker={task.worker_id}, locked_at={task.locked_at}, status={task.status})"
                )
                task.worker_id = None
                task.locked_at = None
                task.status = IndexingTaskStatus.PENDING.value
                session.add(task)

            await session.commit()
            return len(stale_tasks)

    async def recover_orphaned_tasks(self, stale_threshold_minutes: int = 10) -> int:
        """
        Recover tasks stuck in a processing state with no worker assigned.

        This handles the case where a container crashes/restarts mid-pipeline:
        the finally block in _process_task clears worker_id/locked_at, but the
        status remains in a non-terminal processing state (e.g. PARSING, CLONING).
        Since get_next_pending_task only picks up PENDING tasks, these become zombies.

        Condition: non-terminal status + no worker_id + modified_on older than threshold.
        The time guard prevents false positives during normal task pickup.

        Returns:
            Number of tasks recovered
        """
        from datetime import timedelta

        terminal_statuses = [
            IndexingTaskStatus.COMPLETED.value,
            IndexingTaskStatus.FAILED.value,
            IndexingTaskStatus.CANCELLED.value,
            IndexingTaskStatus.PENDING.value,
        ]

        threshold = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=stale_threshold_minutes)

        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.worker_id == None,
                    IndexingTask.status.not_in(terminal_statuses),
                    IndexingTask.is_deleted == False,
                    IndexingTask.modified_on < threshold,
                )
            )

            result = await session.exec(query)
            orphaned_tasks = list(result.all())

            if not orphaned_tasks:
                return 0

            for task in orphaned_tasks:
                logger.warning(
                    f"Recovering orphaned task {task.id} "
                    f"(status={task.status}, modified_on={task.modified_on}, repo={task.repo_name})"
                )
                task.status = IndexingTaskStatus.PENDING.value
                task.current_step = None
                task.progress_percent = 0
                task.started_at = None
                task.processed_files = 0
                session.add(task)

            await session.commit()
            return len(orphaned_tasks)

    async def retry_task(
        self,
        task_id: UUID,
        force: bool = False,
        reset_from_step: Optional[str] = None,
    ) -> Optional[IndexingTask]:
        """
        Reset a task for retry.
        
        Args:
            task_id: Task UUID
            force: Force retry even if max retries exceeded
            reset_from_step: Step to reset from
            
        Returns:
            Updated task or None if not found
            
        Raises:
            ValueError: If task cannot be retried
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.id == task_id,
                    IndexingTask.is_deleted == False
                )
            )
            result = await session.exec(query)
            task = result.one_or_none()
            
            if not task:
                return None
            
            # Allow unlimited retries
            if task.status not in [IndexingTaskStatus.FAILED.value, IndexingTaskStatus.COMPLETED.value, IndexingTaskStatus.CANCELLED.value]:
                raise ValueError(f"Task is currently {task.status}, cannot retry")
            
            # Reset task
            task.status = IndexingTaskStatus.PENDING.value
            task.retry_count += 1
            task.error_message = None
            task.error_step = None
            task.error_details = None
            task.worker_id = None
            task.locked_at = None
            task.completed_at = None
            task.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)
            
            # If resetting from specific step, we keep the data up to that point
            # Otherwise, the worker will handle resumption logic
            
            session.add(task)
            await session.commit()
            await session.refresh(task)
            
            logger.info(f"Task {task_id} reset for retry (attempt {task.retry_count})")
            return task

    async def cancel_task(self, task_id: UUID) -> bool:
        """
        Cancel or soft-delete a task.
        
        Args:
            task_id: Task UUID
            
        Returns:
            True if cancelled, False if not found
            
        Raises:
            ValueError: If task is in a state that cannot be cancelled
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.id == task_id,
                    IndexingTask.is_deleted == False
                )
            )
            result = await session.exec(query)
            task = result.one_or_none()
            
            if not task:
                return False
            
            # If pending, soft delete
            if task.status == IndexingTaskStatus.PENDING.value:
                task.is_deleted = True
                task.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)
            else:
                # Mark as cancelled
                task.status = IndexingTaskStatus.CANCELLED.value
                task.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
                task.modified_on = datetime.now(timezone.utc).replace(tzinfo=None)
            
            session.add(task)
            await session.commit()
            
            return True

    async def get_task_files(
        self,
        task_id: UUID,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[IndexingTaskFile], int]:
        """
        Get files for a task.
        
        Args:
            task_id: Task UUID
            status: Filter by file status
            limit: Maximum files to return
            offset: Pagination offset
            
        Returns:
            Tuple of (files list, total count)
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTaskFile).where(
                and_(
                    IndexingTaskFile.task_id == task_id,
                    IndexingTaskFile.is_deleted == False
                )
            )
            count_query = select(func.count(IndexingTaskFile.id)).where(
                and_(
                    IndexingTaskFile.task_id == task_id,
                    IndexingTaskFile.is_deleted == False
                )
            )
            
            if status:
                query = query.where(IndexingTaskFile.status == status)
                count_query = count_query.where(IndexingTaskFile.status == status)
            
            count_result = await session.exec(count_query)
            total = count_result.one()
            
            query = query.order_by(IndexingTaskFile.file_path)
            query = query.limit(limit).offset(offset)
            
            result = await session.exec(query)
            files = list(result.all())
            
            return files, total

    async def get_task_issues(
        self,
        task_id: UUID,
        severity: Optional[str] = None,
        issue_type: Optional[str] = None,
    ) -> List[IndexingTaskIssue]:
        """
        Get issues for a task.
        
        Args:
            task_id: Task UUID
            severity: Filter by severity
            issue_type: Filter by issue type
            
        Returns:
            List of issues
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTaskIssue).where(
                and_(
                    IndexingTaskIssue.task_id == task_id,
                    IndexingTaskIssue.is_deleted == False
                )
            )
            
            if severity:
                query = query.where(IndexingTaskIssue.severity == severity)
            
            if issue_type:
                query = query.where(IndexingTaskIssue.issue_type == issue_type)
            
            result = await session.exec(query)
            return list(result.all())

    async def get_task_stats(self, task_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Get detailed statistics for a task.
        
        Args:
            task_id: Task UUID
            
        Returns:
            Dictionary of statistics or None if task not found
        """
        async with DbContext.get_session_async() as session:
            # Get task
            task_query = select(IndexingTask).where(IndexingTask.id == task_id)
            task_result = await session.exec(task_query)
            task = task_result.one_or_none()
            
            if not task:
                return None
            
            # Count files by status
            file_counts_query = select(
                IndexingTaskFile.status,
                func.count(IndexingTaskFile.id)
            ).where(
                IndexingTaskFile.task_id == task_id
            ).group_by(IndexingTaskFile.status)
            
            file_counts_result = await session.exec(file_counts_query)
            file_counts = {row[0]: row[1] for row in file_counts_result.all()}
            
            # Count nodes synced
            nodes_synced_query = select(
                func.count(IndexingTaskNode.id).filter(IndexingTaskNode.pushed_to_neo4j == True),
                func.count(IndexingTaskNode.id).filter(IndexingTaskNode.pushed_to_qdrant == True),
                func.count(IndexingTaskNode.id)
            ).where(IndexingTaskNode.task_id == task_id)
            
            nodes_result = await session.exec(nodes_synced_query)
            nodes_row = nodes_result.one()
            
            # Count edges synced
            edges_synced_query = select(
                func.count(IndexingTaskEdge.id).filter(IndexingTaskEdge.pushed_to_neo4j == True),
                func.count(IndexingTaskEdge.id)
            ).where(IndexingTaskEdge.task_id == task_id)
            
            edges_result = await session.exec(edges_synced_query)
            edges_row = edges_result.one()
            
            # Count issues
            issues_count_query = select(func.count(IndexingTaskIssue.id)).where(
                IndexingTaskIssue.task_id == task_id
            )
            issues_result = await session.exec(issues_count_query)
            issues_count = issues_result.one()
            
            return {
                "task_id": task_id,
                "status": task.status,
                "total_files": sum(file_counts.values()),
                "processed_files": file_counts.get(FileProcessingStatus.COMPLETED.value, 0),
                "pending_files": file_counts.get(FileProcessingStatus.PENDING.value, 0),
                "failed_files": file_counts.get(FileProcessingStatus.FAILED.value, 0),
                "total_nodes": nodes_row[2],
                "total_edges": edges_row[1],
                "total_issues": issues_count,
                "nodes_synced_neo4j": nodes_row[0],
                "nodes_synced_qdrant": nodes_row[1],
                "edges_synced_neo4j": edges_row[0],
            }

    async def validate_task_ownership(
        self,
        task_id: UUID,
        user_id: str,
    ) -> Dict[str, Any]:
        """
        Validate if a task belongs to a specific user.

        Args:
            task_id: Task UUID to validate
            user_id: User ID to check ownership against

        Returns:
            Dictionary with validation result
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.id == task_id,
                    IndexingTask.is_deleted == False
                )
            )
            result = await session.exec(query)
            task = result.one_or_none()

            if not task:
                return {
                    "valid": False,
                    "task_id": task_id,
                    "user_id": user_id,
                    "message": "Task not found",
                }

            is_valid = task.user_id == user_id

            return {
                "valid": is_valid,
                "task_id": task_id,
                "user_id": user_id,
                "message": "Task belongs to user" if is_valid else "Task does not belong to user",
            }

    async def list_tasks_by_repository(
        self,
        user_id: str,
        repository_id: UUID,
        status: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Tuple[List[IndexingTask], int]:
        """
        List tasks for a specific repository.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            status: Optional status filter
            limit: Maximum tasks to return
            offset: Pagination offset

        Returns:
            Tuple of (tasks list, total count)
        """
        return await self.list_tasks(
            user_id=user_id,
            repository_id=repository_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def get_latest_task_for_repository(
        self,
        user_id: str,
        repository_id: UUID,
        branch_name: Optional[str] = None,
    ) -> Optional[IndexingTask]:
        """
        Get the most recent indexing task for a repository.

        Args:
            user_id: User identifier
            repository_id: Repository UUID
            branch_name: Optional branch filter

        Returns:
            Most recent task or None
        """
        async with DbContext.get_session_async() as session:
            query = select(IndexingTask).where(
                and_(
                    IndexingTask.user_id == user_id,
                    IndexingTask.repository_id == repository_id,
                    IndexingTask.is_deleted == False
                )
            )

            if branch_name:
                query = query.where(IndexingTask.branch_name == branch_name)

            query = query.order_by(desc(IndexingTask.created_on)).limit(1)

            result = await session.exec(query)
            return result.one_or_none()

    async def get_repository_task_summary(
        self,
        user_id: str,
        repository_id: UUID,
    ) -> Dict[str, Any]:
        """
        Get a summary of indexing tasks for a repository.

        Args:
            user_id: User identifier
            repository_id: Repository UUID

        Returns:
            Summary with counts and branches
        """
        async with DbContext.get_session_async() as session:
            # Count by status
            status_counts_query = select(
                IndexingTask.status,
                func.count(IndexingTask.id)
            ).where(
                and_(
                    IndexingTask.user_id == user_id,
                    IndexingTask.repository_id == repository_id,
                    IndexingTask.is_deleted == False
                )
            ).group_by(IndexingTask.status)

            status_result = await session.exec(status_counts_query)
            status_counts = {row[0]: row[1] for row in status_result.all()}

            # Get unique branches indexed (with at least one completed task)
            branches_query = select(IndexingTask.branch_name).where(
                and_(
                    IndexingTask.user_id == user_id,
                    IndexingTask.repository_id == repository_id,
                    IndexingTask.status == IndexingTaskStatus.COMPLETED.value,
                    IndexingTask.is_deleted == False,
                    IndexingTask.branch_name.isnot(None)
                )
            ).distinct()

            branches_result = await session.exec(branches_query)
            branches_indexed = [row[0] for row in branches_result.all() if row[0]]

            total = sum(status_counts.values())

            return {
                "total_tasks": total,
                "completed_tasks": status_counts.get(IndexingTaskStatus.COMPLETED.value, 0),
                "in_progress_tasks": sum(
                    status_counts.get(s.value, 0)
                    for s in IndexingTaskStatus
                    if s not in [
                        IndexingTaskStatus.COMPLETED,
                        IndexingTaskStatus.FAILED,
                        IndexingTaskStatus.CANCELLED,
                        IndexingTaskStatus.PENDING
                    ]
                ),
                "pending_tasks": status_counts.get(IndexingTaskStatus.PENDING.value, 0),
                "failed_tasks": status_counts.get(IndexingTaskStatus.FAILED.value, 0),
                "branches_indexed": branches_indexed,
            }
