"""
Indexing Pipeline - orchestrates the step-by-step indexing process.

This module provides production-grade indexing with:
- Database persistence at each step
- Crash recovery and resume capability
- Per-file tracking for resumable parsing
- Batched syncing to Neo4j and Qdrant
"""
import asyncio
import hashlib
import logging
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from collections import deque
from typing import Dict, List, Optional, Set, Tuple, Any
from uuid import UUID
from tqdm import tqdm

from sqlmodel import delete

from ..db.context import DbContext
from ..entities import (
    IndexingTask,
    IndexingTaskStatus,
    IndexingTaskFile,
    FileProcessingStatus,
    FileChangeStatus,
    IndexingTaskFileDependency,
    IndexingTaskNode,
    IndexingTaskEdge,
    IndexingTaskIssue,
    IssueSeverity,
)
from ..services import indexing_task_service
from ..utils.encryption import token_encryption
from ..utils.settings import settings

from .git_operations import GitOperations
from .code_analyzer import CodeAnalyzer
from .storage_sync import Neo4jSync, QdrantSync
from ..graph import GraphBuilder
from ..embedding.embedder import EMBEDDINGS_AVAILABLE
from ..core.models.enums import EdgeType

# Import embedder for vector generation
try:
    from ..embedding import Embedder
    EMBEDDINGS_AVAILABLE = True
except ImportError:
    Embedder = None
    EMBEDDINGS_AVAILABLE = False

logger = logging.getLogger(__name__)


class IndexingPipeline:
    """
    Production-grade indexing pipeline.
    
    Orchestrates the complete indexing process with:
    - Database-backed state management
    - Resumable processing at each step
    - Proper error handling and reporting
    """
    
    def __init__(self, task_id: UUID):
        """
        Initialize pipeline for a specific task.
        
        Args:
            task_id: The indexing task UUID
        """
        self.task_id = task_id
        self.git_ops = GitOperations()
        
        # Get shared service instances from registry (lazy import to avoid circular dependency)
        from ..core.service_registry import ServiceRegistry
        embedder = ServiceRegistry.get_embedder()
        self.code_analyzer = CodeAnalyzer(embedder=embedder)
        self.neo4j_sync = ServiceRegistry.get_neo4j_sync()
        self.qdrant_sync = ServiceRegistry.get_qdrant_sync()
    
    async def run(self) -> bool:
        """
        Run the complete indexing pipeline.
        
        Returns:
            True if completed successfully, False if failed
        """
        try:
            # Get task from database
            task = await indexing_task_service.get_task(self.task_id)
            if not task:
                logger.error(f"Task {self.task_id} not found")
                return False
            
            # Determine resume point based on current status
            resume_step = self._get_resume_step(task)
            logger.info(f"Starting pipeline for task {self.task_id} from step: {resume_step}")
            
            # Execute steps in order
            # SYNC_NEO4J and SYNC_QDRANT are combined into _step_sync_all (parallel).
            # Status uses SYNC_NEO4J for crash recovery — both syncs re-run on resume.
            steps = [
                (IndexingTaskStatus.CLONING, self._step_clone, 10),
                (IndexingTaskStatus.FILE_DISCOVERY, self._step_discover_files, 20),
                (IndexingTaskStatus.PARSING, self._step_parse_files, 60),
                (IndexingTaskStatus.CROSS_REFERENCE, self._step_resolve_references, 70),
                (IndexingTaskStatus.ISSUE_DETECTION, self._step_detect_issues, 75),
                (IndexingTaskStatus.CLEARING_OLD_DATA, self._step_clear_old_data, 78),
                (IndexingTaskStatus.SYNC_NEO4J, self._step_sync_all, 95),
                (IndexingTaskStatus.CLEANUP, self._step_cleanup, 100),
            ]
            
            # Find starting point
            start_index = 0
            for i, (status, _, _) in enumerate(steps):
                if status.value == resume_step:
                    start_index = i
                    break
            
            # Execute remaining steps
            for status, step_fn, progress in steps[start_index:]:
                # Check if task was cancelled
                task = await indexing_task_service.get_task(self.task_id)
                if task.status == IndexingTaskStatus.CANCELLED.value:
                    logger.info(f"Task {self.task_id} was cancelled")
                    return False

                # Update status
                await indexing_task_service.update_task_status(
                    self.task_id,
                    status,
                    current_step=status.value,
                    progress_percent=max(0, progress - 10),  # Start of step
                )

                # Execute step with timing and timeout
                step_start = time.monotonic()
                timeout = self._get_step_timeout(status)
                try:
                    await asyncio.wait_for(step_fn(), timeout=timeout)
                except asyncio.TimeoutError:
                    step_elapsed = round(time.monotonic() - step_start, 2)
                    logger.error(f"Step {status.value} timed out after {step_elapsed}s (limit: {timeout}s)")
                    await self._handle_step_error(
                        status,
                        RuntimeError(f"Step {status.value} timed out after {step_elapsed}s")
                    )
                    return False
                except Exception as e:
                    step_elapsed = round(time.monotonic() - step_start, 2)
                    logger.exception(f"Step {status.value} failed after {step_elapsed}s: {e}")
                    await self._handle_step_error(status, e)
                    return False

                step_elapsed = round(time.monotonic() - step_start, 2)
                logger.info(f"Step {status.value} completed in {step_elapsed}s")

                # Update progress
                await indexing_task_service.update_task_status(
                    self.task_id,
                    status,
                    progress_percent=progress,
                )
            
            # Mark as completed
            await indexing_task_service.update_task_status(
                self.task_id,
                IndexingTaskStatus.COMPLETED,
                current_step="COMPLETED",
                progress_percent=100,
            )

            # Clean up previous task's external data (safe — current task is COMPLETED)
            await self._cleanup_previous_task_data()

            # Trigger agents analysis
            asyncio.create_task(self._trigger_agents_analysis())

            # Update final statistics
            await self._update_final_stats()
            
            logger.info(f"Pipeline completed successfully for task {self.task_id}")
            return True
            
        except Exception as e:
            logger.exception(f"Pipeline failed for task {self.task_id}: {e}")
            await self._handle_step_error(IndexingTaskStatus.FAILED, e)
            return False
        finally:
            # Always clean up clone directory if it exists (handles early failures
            # before the CLEANUP step runs)
            await self._ensure_clone_cleaned_up()
    
    def _get_resume_step(self, task: IndexingTask) -> str:
        """Determine which step to resume from."""
        # If pending, start from beginning
        if task.status == IndexingTaskStatus.PENDING.value:
            return IndexingTaskStatus.CLONING.value

        # If failed, resume from error step
        if task.status == IndexingTaskStatus.FAILED.value:
            resume = task.error_step or IndexingTaskStatus.CLONING.value
            # SYNC_QDRANT was merged into SYNC_NEO4J (_step_sync_all).
            # Tasks that failed at SYNC_QDRANT should resume from SYNC_NEO4J
            # which re-runs both syncs (both are idempotent).
            if resume == IndexingTaskStatus.SYNC_QDRANT.value:
                resume = IndexingTaskStatus.SYNC_NEO4J.value
            return resume

        # Otherwise, resume from current step
        if task.status == IndexingTaskStatus.SYNC_QDRANT.value:
            return IndexingTaskStatus.SYNC_NEO4J.value
        return task.status
    
    async def _handle_step_error(self, status: IndexingTaskStatus, error: Exception) -> None:
        """Handle errors during pipeline execution."""
        error_details = {
            "type": type(error).__name__,
            "message": str(error),
            "traceback": None,  # Could add traceback here if needed
        }
        
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.FAILED,
            error_message=str(error)[:5000],  # Truncate if too long
            error_step=status.value,
            error_details=error_details,
        )

    def _get_step_timeout(self, status: IndexingTaskStatus) -> int:
        """Get timeout for a pipeline step."""
        timeout_map = {
            IndexingTaskStatus.CLONING: settings.step_timeout_cloning,
            IndexingTaskStatus.PARSING: settings.step_timeout_parsing,
            IndexingTaskStatus.SYNC_NEO4J: settings.step_timeout_sync_neo4j,
            IndexingTaskStatus.SYNC_QDRANT: settings.step_timeout_sync_qdrant,
        }
        return timeout_map.get(status, settings.step_timeout_default)

    async def _clear_existing_task_files(self) -> None:
        """Remove previously detected files for this task before rediscovery."""
        async with DbContext.get_session_async() as session:
            delete_stmt = delete(IndexingTaskFile).where(IndexingTaskFile.task_id == self.task_id)
            result = await session.exec(delete_stmt)
            deleted = result.rowcount or 0
            if deleted:
                logger.info(f"Removed {deleted} stale file records for task {self.task_id}")
            await session.commit()

    async def _clear_postgres_graph_data(self) -> None:
        """Purge previously persisted graph artifacts for this task."""
        async with DbContext.get_session_async() as session:
            edges_result = await session.exec(
                delete(IndexingTaskEdge).where(IndexingTaskEdge.task_id == self.task_id)
            )
            issues_result = await session.exec(
                delete(IndexingTaskIssue).where(IndexingTaskIssue.task_id == self.task_id)
            )
            nodes_result = await session.exec(
                delete(IndexingTaskNode).where(IndexingTaskNode.task_id == self.task_id)
            )
            await session.commit()

        deleted_edges = edges_result.rowcount or 0
        deleted_issues = issues_result.rowcount or 0
        deleted_nodes = nodes_result.rowcount or 0

        if deleted_edges or deleted_issues or deleted_nodes:
            logger.info(
                "Cleared stale PostgreSQL data for task %s: %d nodes, %d edges, %d issues",
                self.task_id,
                deleted_nodes,
                deleted_edges,
                deleted_issues,
            )

    async def _load_previous_file_hashes(self, previous_task_id: UUID) -> Dict[str, str]:
        """Load file_path -> file_hash mapping from a previous task."""
        from sqlmodel import select
        async with DbContext.get_session_async() as session:
            query = select(
                IndexingTaskFile.file_path,
                IndexingTaskFile.file_hash,
            ).where(
                IndexingTaskFile.task_id == previous_task_id,
                IndexingTaskFile.file_hash != None,
                IndexingTaskFile.change_status != FileChangeStatus.DELETED.value,
            )
            result = await session.exec(query)
            return {row.file_path: row.file_hash for row in result.all()}

    @staticmethod
    def _detect_renames(
        previous_hashes: Dict[str, str],
        current_hashes: Dict[str, str],
    ) -> List[Tuple[str, str]]:
        """
        Detect file renames by matching content hashes.

        If a file was DELETED and a NEW file has the same hash,
        it's likely a rename.

        Returns: List of (old_path, new_path) tuples
        """
        # Build reverse maps: hash → path (only for deleted / new files)
        prev_by_hash: Dict[str, str] = {}
        for path, hash_val in previous_hashes.items():
            if path not in current_hashes:  # Only consider deleted files
                prev_by_hash[hash_val] = path

        curr_by_hash: Dict[str, str] = {}
        for path, hash_val in current_hashes.items():
            if path not in previous_hashes:  # Only consider new files
                curr_by_hash[hash_val] = path

        renames = []
        for hash_val, old_path in prev_by_hash.items():
            if hash_val in curr_by_hash:
                new_path = curr_by_hash[hash_val]
                renames.append((old_path, new_path))

        return renames

    @staticmethod
    def _summarize_changes(file_records: List[IndexingTaskFile]) -> str:
        """Summarize file change counts for logging."""
        counts: Dict[str, int] = {}
        for f in file_records:
            status = f.change_status or "UNKNOWN"
            counts[status] = counts.get(status, 0) + 1
        return ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))

    async def _load_previous_dependency_graph(
        self,
        previous_task_id: UUID,
    ) -> Dict[str, Set[str]]:
        """
        Load the file-level dependency graph from the previous task.

        Returns a reverse dependency map:
          { target_file → set of files that import from it }

        This is the reverse direction because we need to answer:
        "If file X changed, which files are affected?"
        """
        from sqlmodel import select
        async with DbContext.get_session_async() as session:
            query = select(IndexingTaskFileDependency).where(
                IndexingTaskFileDependency.task_id == previous_task_id,
            )
            result = await session.exec(query)
            deps = list(result.all())

        reverse_deps: Dict[str, Set[str]] = {}
        for dep in deps:
            if dep.target_file_path not in reverse_deps:
                reverse_deps[dep.target_file_path] = set()
            reverse_deps[dep.target_file_path].add(dep.source_file_path)

        return reverse_deps

    @staticmethod
    def _expand_changed_set_transitively(
        directly_changed: Set[str],
        reverse_deps: Dict[str, Set[str]],
    ) -> Set[str]:
        """
        Given a set of directly changed files and a reverse dependency map,
        transitively expand to include all files that depend on changed files.

        Uses BFS to avoid infinite loops in circular dependencies.

        Returns:
            The expanded set (includes the original directly_changed files).
        """
        expanded = set(directly_changed)
        queue = deque(directly_changed)

        while queue:
            current = queue.popleft()
            dependents = reverse_deps.get(current, set())
            for dep in dependents:
                if dep not in expanded:
                    expanded.add(dep)
                    queue.append(dep)

        newly_added = expanded - directly_changed
        if newly_added:
            logger.info(
                f"Dependency expansion: {len(directly_changed)} directly changed → "
                f"{len(expanded)} total ({len(newly_added)} impacted by dependencies)"
            )

        return expanded

    async def _extract_file_dependencies(self) -> None:
        """
        Extract file-level dependency graph from IMPORTS edges.

        For each IMPORTS edge (source_node → target_node), look up which
        files those nodes belong to. If they're in different files,
        record a file dependency: source_file → target_file.
        """
        from sqlmodel import select

        async with DbContext.get_session_async() as session:
            # Build node_id → file_path mapping
            node_query = select(
                IndexingTaskNode.node_id,
                IndexingTaskNode.file_path,
            ).where(
                IndexingTaskNode.task_id == self.task_id,
                IndexingTaskNode.file_path != None,
            )
            result = await session.exec(node_query)
            node_to_file = {row.node_id: row.file_path for row in result.all()}

            # Get all IMPORTS edges
            edge_query = select(IndexingTaskEdge).where(
                IndexingTaskEdge.task_id == self.task_id,
                IndexingTaskEdge.edge_type == EdgeType.IMPORTS.value,
            )
            result = await session.exec(edge_query)
            import_edges = list(result.all())

            # Build file-level dependencies (deduplicated)
            seen: Set[Tuple[str, str]] = set()
            dependencies = []

            for edge in import_edges:
                src_file = node_to_file.get(edge.source_node_id)
                dst_file = node_to_file.get(edge.target_node_id)

                if src_file and dst_file and src_file != dst_file:
                    key = (src_file, dst_file)
                    if key not in seen:
                        seen.add(key)
                        dependencies.append(
                            IndexingTaskFileDependency(
                                task_id=self.task_id,
                                source_file_path=src_file[:2000],
                                target_file_path=dst_file[:2000],
                            )
                        )

            # Batch insert
            batch_size = settings.db_batch_size
            for i in range(0, len(dependencies), batch_size):
                batch = dependencies[i:i + batch_size]
                for dep in batch:
                    session.add(dep)
                await session.flush()

            await session.commit()

        logger.info(f"Extracted {len(dependencies)} file-level dependencies")

    async def _step_clone(self) -> None:
        """Step 1: Clone the repository."""
        logger.info(f"Cloning repository for task {self.task_id}")
        
        # Get task details
        task = await indexing_task_service.get_task(self.task_id)
        
        # Decrypt token if present
        github_token = None
        if task.github_token_encrypted:
            github_token = token_encryption.decrypt(task.github_token_encrypted)
        
        # Clone repository
        clone_path = await self.git_ops.clone_repository(
            repo_url=task.repo_url,
            branch=task.branch_name,
            github_token=github_token,
            task_id=str(self.task_id),
        )
        
        # Capture commit hash for future diffs
        commit_hash = await self.git_ops.get_commit_hash(clone_path)

        # Update task with clone path and commit hash
        update_kwargs = {"clone_path": str(clone_path)}
        if commit_hash:
            update_kwargs["commit_hash"] = commit_hash
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.CLONING,
            **update_kwargs,
        )

        logger.info(f"Repository cloned to {clone_path} (commit: {commit_hash or 'unknown'})")
    
    async def _validate_previous_task_data(self, previous_task_id: UUID) -> bool:
        """
        Validate that the previous task has usable data for incremental indexing.
        Returns True if data is sufficient, False if we should fall back to full index.
        """
        from sqlmodel import select, func

        async with DbContext.get_session_async() as session:
            file_count = await session.exec(
                select(func.count()).select_from(IndexingTaskFile).where(
                    IndexingTaskFile.task_id == previous_task_id,
                )
            )
            files = file_count.first()

            node_count = await session.exec(
                select(func.count()).select_from(IndexingTaskNode).where(
                    IndexingTaskNode.task_id == previous_task_id,
                )
            )
            nodes = node_count.first()

            if files == 0 or nodes == 0:
                logger.warning(
                    f"Previous task {previous_task_id} has insufficient data "
                    f"(files={files}, nodes={nodes}). Falling back to full index."
                )
                return False

            return True

    async def _cleanup_partial_carry_forward(self) -> None:
        """Remove any partially copied nodes/edges/issues for the current task."""
        async with DbContext.get_session_async() as session:
            await session.exec(
                delete(IndexingTaskNode).where(
                    IndexingTaskNode.task_id == self.task_id
                )
            )
            await session.exec(
                delete(IndexingTaskEdge).where(
                    IndexingTaskEdge.task_id == self.task_id
                )
            )
            await session.exec(
                delete(IndexingTaskIssue).where(
                    IndexingTaskIssue.task_id == self.task_id
                )
            )
            await session.commit()

    async def _step_discover_files(self) -> None:
        """Step 2: Discover and register source files."""
        logger.info(f"Discovering files for task {self.task_id}")

        await self._clear_existing_task_files()

        task = await indexing_task_service.get_task(self.task_id)
        clone_path = Path(task.clone_path)

        # Validate previous task data before proceeding with incremental
        if task.is_incremental and task.previous_task_id:
            data_valid = await self._validate_previous_task_data(task.previous_task_id)
            if not data_valid:
                await indexing_task_service.update_task_status(
                    self.task_id,
                    IndexingTaskStatus.FILE_DISCOVERY,
                    is_incremental=False,
                    incremental_depth=0,
                )
                task.is_incremental = False
                logger.info("Switched to full index due to missing previous task data")

        # Detect languages and find source files
        detected_files, detected_languages = await self.code_analyzer.discover_files(clone_path)

        # If incremental, load previous file hashes for comparison
        previous_hashes: Dict[str, str] = {}
        if task.is_incremental and task.previous_task_id:
            previous_hashes = await self._load_previous_file_hashes(task.previous_task_id)

        # Build file records with change_status
        file_records = []
        current_paths = set()

        for file_info in detected_files:
            path = file_info["path"]
            current_hash = file_info.get("hash")
            current_paths.add(path)

            # Determine change status
            if not task.is_incremental:
                change_status = FileChangeStatus.NEW.value
            elif path not in previous_hashes:
                change_status = FileChangeStatus.NEW.value
            elif current_hash == previous_hashes[path]:
                change_status = FileChangeStatus.UNCHANGED.value
            else:
                change_status = FileChangeStatus.MODIFIED.value

            file_records.append(
                IndexingTaskFile(
                    task_id=self.task_id,
                    file_path=path[:2000],
                    language=file_info["language"],
                    file_size=file_info.get("size"),
                    file_hash=current_hash,
                    status=FileProcessingStatus.PENDING.value,
                    change_status=change_status,
                )
            )

        # Create DELETED records for files that existed before but don't now
        if task.is_incremental:
            for prev_path, prev_hash in previous_hashes.items():
                if prev_path not in current_paths:
                    file_records.append(
                        IndexingTaskFile(
                            task_id=self.task_id,
                            file_path=prev_path[:2000],
                            file_hash=prev_hash,
                            status=FileProcessingStatus.SKIPPED.value,
                            change_status=FileChangeStatus.DELETED.value,
                        )
                    )

        # Detect file renames (deleted file + new file with same hash)
        if task.is_incremental and previous_hashes:
            current_hashes = {f.file_path: f.file_hash for f in file_records if f.file_hash}
            renames = self._detect_renames(previous_hashes, current_hashes)
            if renames:
                rename_old_paths = {old for old, _ in renames}
                rename_new_paths = {new for _, new in renames}
                # Re-classify: DELETED → skip, NEW → RENAMED
                for record in file_records:
                    if record.file_path in rename_old_paths and record.change_status == FileChangeStatus.DELETED.value:
                        # Remove the DELETED record by marking it SKIPPED (it's a rename source)
                        record.change_status = FileChangeStatus.RENAMED.value
                    elif record.file_path in rename_new_paths and record.change_status == FileChangeStatus.NEW.value:
                        record.change_status = FileChangeStatus.RENAMED.value
                        record.status = FileProcessingStatus.COMPLETED.value  # Skip re-parsing
                logger.info(f"Detected {len(renames)} file renames: {renames}")

        # Phase 2: Expand changed set using dependency graph
        if task.is_incremental and task.previous_task_id:
            directly_changed = {
                f.file_path for f in file_records
                if f.change_status in (FileChangeStatus.MODIFIED.value, FileChangeStatus.NEW.value)
            }
            deleted_files = {
                f.file_path for f in file_records
                if f.change_status == FileChangeStatus.DELETED.value
            }

            reverse_deps = await self._load_previous_dependency_graph(task.previous_task_id)

            if reverse_deps:
                must_reanalyze = self._expand_changed_set_transitively(
                    directly_changed | deleted_files,
                    reverse_deps,
                )

                for record in file_records:
                    if (
                        record.change_status == FileChangeStatus.UNCHANGED.value
                        and record.file_path in must_reanalyze
                    ):
                        record.change_status = FileChangeStatus.MODIFIED.value
                        record.impacted_by_dependency = True
            else:
                logger.warning(
                    "No dependency graph found for previous task — "
                    "falling back to Phase 1 behavior (no expansion)"
                )

        # Bulk insert files in batches
        batch_size = settings.db_batch_size
        async with DbContext.get_session_async() as session:
            for i in tqdm(range(0, len(file_records), batch_size), desc="Registering files", unit="batch"):
                batch = file_records[i:i + batch_size]
                session.add_all(batch)
                await session.commit()

        # Log change summary and collect metrics for incremental tasks
        if task.is_incremental:
            summary = self._summarize_changes(file_records)
            logger.info(f"Incremental diff: {summary}")

            # Collect incremental metrics
            counts: Dict[str, int] = {}
            for f in file_records:
                status = f.change_status or "UNKNOWN"
                counts[status] = counts.get(status, 0) + 1
            dep_impacted = sum(1 for f in file_records if f.impacted_by_dependency)

            metrics = {
                "total_files": len(detected_files),
                "unchanged_files": counts.get(FileChangeStatus.UNCHANGED.value, 0),
                "modified_files": counts.get(FileChangeStatus.MODIFIED.value, 0),
                "new_files": counts.get(FileChangeStatus.NEW.value, 0),
                "deleted_files": counts.get(FileChangeStatus.DELETED.value, 0),
                "renamed_files": counts.get(FileChangeStatus.RENAMED.value, 0),
                "dependency_impacted_files": dep_impacted,
                "files_re_analyzed": counts.get(FileChangeStatus.MODIFIED.value, 0)
                    + counts.get(FileChangeStatus.NEW.value, 0),
                "files_carried_forward": counts.get(FileChangeStatus.UNCHANGED.value, 0)
                    + counts.get(FileChangeStatus.RENAMED.value, 0),
            }
            await indexing_task_service.update_task_status(
                self.task_id,
                IndexingTaskStatus.FILE_DISCOVERY,
                incremental_metrics=metrics,
            )

        # Update task with detected languages and file count
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.FILE_DISCOVERY,
            detected_languages=detected_languages,
            total_files=len(detected_files),
            processed_files=0,
        )

        logger.info(f"Discovered {len(detected_files)} files in {len(detected_languages)} languages")
    
    async def _step_parse_files(self) -> None:
        """
        Step 3: Parse files and extract code entities using two-pass analysis.

        This uses the same approach as poc-ref:
        - Pass 1: Build global symbol table by analyzing all files
        - Pass 2: Resolve cross-file references using the symbol table

        For incremental tasks, unchanged files are carried forward from the
        previous task instead of being re-analyzed with tree-sitter.
        """
        logger.info(f"Parsing files for task {self.task_id}")

        await self._clear_postgres_graph_data()

        task = await indexing_task_service.get_task(self.task_id)
        clone_path = Path(task.clone_path)

        if task.is_incremental and task.previous_task_id:
            await self._parse_incremental(task, clone_path)
        else:
            await self._parse_full(task, clone_path)

    async def _parse_full(self, task: IndexingTask, clone_path: Path) -> None:
        """Full parse — existing behavior, no incremental logic."""
        # Get all files for this task
        files, _ = await indexing_task_service.get_task_files(
            self.task_id,
            status=FileProcessingStatus.PENDING.value,
            limit=10000,
        )

        if not files:
            logger.warning("No files to parse")
            return

        total_files = len(files)
        logger.info(f"Analyzing {total_files} files with two-pass approach...")

        # Convert to format expected by analyze_repository
        file_info_list = []
        for file_record in files:
            file_path = clone_path / file_record.file_path
            file_info_list.append({
                "path": file_record.file_path,
                "absolute_path": str(file_path),
                "language": file_record.language,
            })

        # Update progress before analysis
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.PARSING,
            progress_percent=25,
            processed_files=0,
        )

        start_time = time.time()

        # Run two-pass analysis (like poc-ref)
        builder = await self.code_analyzer.analyze_repository(
            repo_path=clone_path,
            files=file_info_list,
            detect_issues=True,
            repo_namespace=task.repo_url,
            task_id=str(self.task_id),
        )

        analysis_time = time.time() - start_time
        logger.info(f"Two-pass analysis completed in {analysis_time:.2f}s")

        # Log analysis statistics
        stats = builder.get_statistics()
        logger.info(
            f"Analysis results: {stats.get('nodes', 0)} nodes, "
            f"{len(builder.edges)} edges, {len(builder.contents)} content nodes, "
            f"{len(builder.vectors)} vector nodes, {len(builder.issues)} issues"
        )

        # Update progress to 50%
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.PARSING,
            progress_percent=50,
        )

        # Persist all results to database
        await self._persist_graph_builder_results(builder)

        # Update all file records as completed
        for file_record in files:
            await self._update_file_status(
                file_record.id,
                FileProcessingStatus.COMPLETED,
                processing_duration_ms=int(analysis_time * 1000 / total_files),
            )

        # Final update
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.PARSING,
            processed_files=total_files,
            progress_percent=60,
        )

        logger.info(
            f"Persisted {len(builder.nodes)} nodes, {len(builder.edges)} edges, "
            f"{len(builder.contents)} content nodes, {len(builder.vectors)} vectors"
        )

    async def _parse_incremental(self, task: IndexingTask, clone_path: Path) -> None:
        """
        Incremental parsing:
        1. Load previous task's nodes into the GraphBuilder symbol table
        2. Only analyze files with change_status in (NEW, MODIFIED)
        3. Carry forward nodes/edges/issues for UNCHANGED files
        """
        from sqlmodel import select
        from ..core.models import NodeInfo, NodeKind
        from ..core.models.base import Span
        from ..core.utils import sha1_text

        # Step 1: Get file change sets and carry forward unchanged data
        try:
            changed_files, unchanged_files = await self._get_file_change_sets()

            logger.info(
                f"Incremental parse: {len(changed_files)} files to analyze, "
                f"{len(unchanged_files)} files to carry forward"
            )

            # Step 2: Carry forward unchanged nodes and populate symbol table
            builder = GraphBuilder(repo_namespace=task.repo_url)

            # Create REPOSITORY node for the current task first
            # (needed before carry-forward so we can remap REPOSITORY edges)
            from ..core.utils import sha1_text as _sha1
            new_repo_id = _sha1(f"REPOSITORY|{task.repo_url}|{str(self.task_id)}")

            # Get the previous REPOSITORY node id for edge remapping
            old_repo_id = None
            if task.previous_task_id:
                old_repo_id = await self._get_previous_repo_node_id(task.previous_task_id)

            # Load rename mapping (new_path → old_path) for carry-forward
            rename_map = await self._get_rename_mapping()

            # Carry forward unchanged nodes, edges, issues
            carried_nodes = 0
            carried_edges = 0
            carried_issues = 0

            if unchanged_files:
                carried_nodes, carried_edges, carried_issues = await self._carry_forward_unchanged(
                    previous_task_id=task.previous_task_id,
                    unchanged_file_paths=unchanged_files,
                    builder=builder,
                    old_repo_id=old_repo_id,
                    new_repo_id=new_repo_id,
                    rename_map=rename_map,
                )

            logger.info(
                f"Carried forward {carried_nodes} nodes, {carried_edges} edges, "
                f"{carried_issues} issues from previous task"
            )
        except Exception as e:
            logger.error(
                f"Carry-forward failed: {e}. "
                f"Cleaning up and falling back to full index."
            )
            await self._cleanup_partial_carry_forward()

            await indexing_task_service.update_task_status(
                self.task_id,
                IndexingTaskStatus.PARSING,
                is_incremental=False,
                incremental_depth=0,
            )
            await self._parse_full(task, clone_path)
            return

        # Step 3: Analyze only changed files
        changed_file_infos = await self._get_file_infos_for_paths(changed_files, clone_path)

        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.PARSING,
            progress_percent=25,
            processed_files=0,
        )

        start_time = time.time()

        if changed_file_infos:
            builder = await self.code_analyzer.analyze_repository(
                repo_path=clone_path,
                files=changed_file_infos,
                detect_issues=True,
                repo_namespace=task.repo_url,
                task_id=str(self.task_id),
                existing_builder=builder,
            )
        else:
            # No changed files — just add the REPOSITORY node to the builder
            from ..core.models import NodeInfo as NI, NodeKind as NK
            repo_node = NI(
                id=new_repo_id,
                kind=NK.REPOSITORY,
                qname=task.repo_url,
                name=task.repo_name,
                file="",
                language="",
                hash="",
                metadata={"repo_url": task.repo_url},
            )
            builder.add_analysis({new_repo_id: repo_node}, [], [], [], [])

        analysis_time = time.time() - start_time
        logger.info(f"Incremental analysis completed in {analysis_time:.2f}s")

        # Update progress to 50%
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.PARSING,
            progress_percent=50,
        )

        # Persist newly analyzed results to database
        await self._persist_graph_builder_results(builder)

        # Mark all file records appropriately
        all_files, _ = await indexing_task_service.get_task_files(
            self.task_id,
            limit=10000,
        )
        total_files = len([f for f in all_files if f.change_status != FileChangeStatus.DELETED.value])
        for file_record in all_files:
            if file_record.change_status == FileChangeStatus.DELETED.value:
                continue
            await self._update_file_status(
                file_record.id,
                FileProcessingStatus.COMPLETED,
            )

        # Final update
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.PARSING,
            processed_files=total_files,
            progress_percent=60,
        )

        stats = builder.get_statistics()
        logger.info(
            f"Incremental results: {stats.get('nodes', 0)} new nodes analyzed, "
            f"{carried_nodes} nodes carried forward"
        )

    async def _get_file_change_sets(self) -> Tuple[set, set]:
        """Get sets of changed and unchanged file paths."""
        from sqlmodel import select
        async with DbContext.get_session_async() as session:
            query = select(
                IndexingTaskFile.file_path,
                IndexingTaskFile.change_status,
            ).where(
                IndexingTaskFile.task_id == self.task_id,
            )
            result = await session.exec(query)
            rows = result.all()

        changed = set()
        unchanged = set()
        for row in rows:
            if row.change_status in (FileChangeStatus.NEW.value, FileChangeStatus.MODIFIED.value):
                changed.add(row.file_path)
            elif row.change_status in (FileChangeStatus.UNCHANGED.value, FileChangeStatus.RENAMED.value):
                unchanged.add(row.file_path)
            # DELETED files are neither changed nor unchanged
        return changed, unchanged

    async def _get_rename_mapping(self) -> Dict[str, str]:
        """
        Build new_path → old_path mapping for renamed files.
        Looks at RENAMED records: files with the same hash that were DELETED in previous
        task and NEW in current task.
        """
        from sqlmodel import select
        async with DbContext.get_session_async() as session:
            query = select(
                IndexingTaskFile.file_path,
                IndexingTaskFile.file_hash,
                IndexingTaskFile.change_status,
            ).where(
                IndexingTaskFile.task_id == self.task_id,
                IndexingTaskFile.change_status == FileChangeStatus.RENAMED.value,
            )
            result = await session.exec(query)
            renamed_records = result.all()

        if not renamed_records:
            return {}

        # Group by hash to pair old_path (source, from previous task) with new_path
        # RENAMED records come in pairs: one with old path, one with new path
        # The one with old path was DELETED (prev_path not in current), the one with
        # new path was NEW (not in previous). Both are marked RENAMED.
        by_hash: Dict[str, List[Tuple[str, str]]] = {}
        for row in renamed_records:
            h = row.file_hash
            if h not in by_hash:
                by_hash[h] = []
            by_hash[h].append((row.file_path, row.change_status))

        # Load previous task's file paths to distinguish old vs new
        task = await indexing_task_service.get_task(self.task_id)
        if not task.previous_task_id:
            return {}
        prev_hashes = await self._load_previous_file_hashes(task.previous_task_id)

        rename_map: Dict[str, str] = {}  # new_path → old_path
        for hash_val, paths in by_hash.items():
            old_path = None
            new_path = None
            for path, _ in paths:
                if path in prev_hashes:
                    old_path = path
                else:
                    new_path = path
            if old_path and new_path:
                rename_map[new_path] = old_path

        return rename_map

    async def _get_previous_repo_node_id(self, previous_task_id: UUID) -> Optional[str]:
        """Get the REPOSITORY node_id from the previous task."""
        from sqlmodel import select
        async with DbContext.get_session_async() as session:
            query = select(IndexingTaskNode.node_id).where(
                IndexingTaskNode.task_id == previous_task_id,
                IndexingTaskNode.node_type == "REPOSITORY",
            ).limit(1)
            result = await session.exec(query)
            row = result.one_or_none()
            return row

    async def _carry_forward_unchanged(
        self,
        previous_task_id: UUID,
        unchanged_file_paths: set,
        builder: GraphBuilder,
        old_repo_id: Optional[str],
        new_repo_id: str,
        rename_map: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, int, int]:
        """
        Load nodes from the previous task for unchanged files.
        Populates the GraphBuilder's global_symbol_table so cross-file
        resolution works for changed files.
        Also copies nodes/edges/issues to the current task in PostgreSQL.

        For renamed files, rename_map provides new_path → old_path mapping.
        Nodes are queried by old_path from previous task, then stored with new_path.

        Returns:
            Tuple of (nodes_copied, edges_copied, issues_copied)
        """
        from sqlmodel import select
        from ..core.models import NodeInfo as NI, NodeKind as NK

        rename_map = rename_map or {}
        # Build reverse map: old_path → new_path for path remapping
        reverse_rename = {v: k for k, v in rename_map.items()}

        nodes_copied = 0
        edges_copied = 0
        issues_copied = 0

        batch_size = settings.db_batch_size

        # For querying previous task, we need old paths for renamed files
        query_paths = set()
        for path in unchanged_file_paths:
            if path in rename_map:
                query_paths.add(rename_map[path])  # Use old path for query
            else:
                query_paths.add(path)
        unchanged_list = list(query_paths)

        # --- Copy nodes ---
        # Process in chunks to avoid huge IN clauses
        previous_node_ids = set()
        chunk_size = 500
        for chunk_start in range(0, len(unchanged_list), chunk_size):
            chunk = unchanged_list[chunk_start:chunk_start + chunk_size]

            async with DbContext.get_session_async() as session:
                query = select(IndexingTaskNode).where(
                    IndexingTaskNode.task_id == previous_task_id,
                    IndexingTaskNode.file_path.in_(chunk),
                )
                result = await session.exec(query)
                previous_nodes = list(result.all())

                node_batch = []
                for prev_node in previous_nodes:
                    # Remap file_path for renamed files
                    new_file_path = reverse_rename.get(prev_node.file_path, prev_node.file_path)
                    previous_node_ids.add(prev_node.node_id)

                    # For renamed files, nodes need re-pushing with updated file_path.
                    # For truly unchanged files, nodes will be re-tagged in-place
                    # in Neo4j/Qdrant (Phase 3 optimization), so mark as already synced.
                    is_renamed = new_file_path != prev_node.file_path
                    new_node = IndexingTaskNode(
                        task_id=self.task_id,
                        node_id=prev_node.node_id,
                        node_type=prev_node.node_type,
                        name=prev_node.name,
                        qualified_name=prev_node.qualified_name,
                        file_path=new_file_path,
                        start_line=prev_node.start_line,
                        end_line=prev_node.end_line,
                        language=prev_node.language,
                        docstring=prev_node.docstring,
                        code_snippet=prev_node.code_snippet,
                        embedding_text=prev_node.embedding_text,
                        embedding_vector=prev_node.embedding_vector,
                        properties=prev_node.properties,
                        pushed_to_neo4j=not is_renamed,
                        pushed_to_qdrant=not is_renamed,
                    )
                    node_batch.append(new_node)

                    # Add to symbol table for cross-file resolution
                    if (prev_node.qualified_name and
                            prev_node.node_type not in ("CONTENT", "VECTOR", "EXTERNAL")):
                        node_info = NI(
                            id=prev_node.node_id,
                            kind=NK(prev_node.node_type),
                            qname=prev_node.qualified_name,
                            name=prev_node.name or "",
                            file=new_file_path or "",
                            language=prev_node.language or "",
                            span=None,
                        )
                        builder.global_symbol_table[prev_node.qualified_name] = node_info

                # Batch insert nodes
                for i in range(0, len(node_batch), batch_size):
                    batch = node_batch[i:i + batch_size]
                    session.add_all(batch)
                    await session.commit()
                nodes_copied += len(node_batch)

        # --- Copy edges ---
        # Only carry forward edges where BOTH endpoints are in unchanged files
        async with DbContext.get_session_async() as session:
            query = select(IndexingTaskEdge).where(
                IndexingTaskEdge.task_id == previous_task_id,
            )
            result = await session.exec(query)
            previous_edges = list(result.all())

        edge_batch = []
        for edge in previous_edges:
            src_id = edge.source_node_id
            tgt_id = edge.target_node_id

            # Both endpoints must be in unchanged files
            if src_id not in previous_node_ids and tgt_id not in previous_node_ids:
                continue

            # At least one endpoint must be in unchanged nodes
            src_in = src_id in previous_node_ids
            tgt_in = tgt_id in previous_node_ids

            # Remap REPOSITORY source references
            if src_id == old_repo_id:
                src_id = new_repo_id
                src_in = True  # The new repo node will exist

            # Only carry forward if both endpoints will exist in the new task
            if src_in and tgt_in:
                new_edge = IndexingTaskEdge(
                    task_id=self.task_id,
                    source_node_id=src_id,
                    target_node_id=tgt_id,
                    edge_type=edge.edge_type,
                    properties=edge.properties,
                    pushed_to_neo4j=False,
                )
                edge_batch.append(new_edge)

        if edge_batch:
            async with DbContext.get_session_async() as session:
                for i in range(0, len(edge_batch), batch_size):
                    batch = edge_batch[i:i + batch_size]
                    session.add_all(batch)
                    await session.commit()
            edges_copied = len(edge_batch)

        # --- Copy issues ---
        for chunk_start in range(0, len(unchanged_list), chunk_size):
            chunk = unchanged_list[chunk_start:chunk_start + chunk_size]

            async with DbContext.get_session_async() as session:
                query = select(IndexingTaskIssue).where(
                    IndexingTaskIssue.task_id == previous_task_id,
                    IndexingTaskIssue.file_path.in_(chunk),
                )
                result = await session.exec(query)
                previous_issues = list(result.all())

                issue_batch = []
                for prev_issue in previous_issues:
                    issue_file_path = reverse_rename.get(prev_issue.file_path, prev_issue.file_path)
                    new_issue = IndexingTaskIssue(
                        task_id=self.task_id,
                        issue_type=prev_issue.issue_type,
                        severity=prev_issue.severity,
                        message=prev_issue.message,
                        file_path=issue_file_path,
                        line_number=prev_issue.line_number,
                        column_number=prev_issue.column_number,
                        code_snippet=prev_issue.code_snippet[:5000] if prev_issue.code_snippet else None,
                    )
                    issue_batch.append(new_issue)

                for i in range(0, len(issue_batch), batch_size):
                    batch = issue_batch[i:i + batch_size]
                    session.add_all(batch)
                    await session.commit()
                issues_copied += len(issue_batch)

        logger.info(
            f"Carried forward {nodes_copied} nodes, {edges_copied} edges, "
            f"{issues_copied} issues; {len(builder.global_symbol_table)} symbols in table"
        )
        return nodes_copied, edges_copied, issues_copied

    async def _get_file_infos_for_paths(
        self,
        file_paths: set,
        clone_path: Path,
    ) -> List[Dict[str, Any]]:
        """Get file info dicts for a set of file paths (for analyze_repository)."""
        from sqlmodel import select
        if not file_paths:
            return []
        async with DbContext.get_session_async() as session:
            query = select(IndexingTaskFile).where(
                IndexingTaskFile.task_id == self.task_id,
                IndexingTaskFile.file_path.in_(list(file_paths)),
            )
            result = await session.exec(query)
            file_records = list(result.all())

        file_info_list = []
        for fr in file_records:
            abs_path = clone_path / fr.file_path
            file_info_list.append({
                "path": fr.file_path,
                "absolute_path": str(abs_path),
                "language": fr.language,
            })
        return file_info_list
    
    async def _persist_file_results(
        self,
        file_id: UUID,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
        issues: List[Dict[str, Any]],
    ) -> None:
        """Persist parsing results to database."""
        async with DbContext.get_session_async() as session:
            # Add nodes
            for node_data in nodes:
                raw_name = node_data["name"]
                raw_qname = node_data.get("qualified_name")
                raw_fpath = node_data.get("file_path")
                node = IndexingTaskNode(
                    task_id=self.task_id,
                    file_id=file_id,
                    node_id=node_data["id"][:500],
                    node_type=node_data["type"],
                    name=raw_name[:500] if raw_name else raw_name,
                    qualified_name=raw_qname[:1000] if raw_qname else raw_qname,
                    file_path=raw_fpath[:2000] if raw_fpath else raw_fpath,
                    start_line=node_data.get("start_line"),
                    end_line=node_data.get("end_line"),
                    code_snippet=node_data.get("code_snippet"),
                    docstring=node_data.get("docstring"),
                    language=node_data.get("language"),
                    properties=node_data.get("properties"),
                    embedding_vector=node_data.get("embedding"),
                    embedding_text=node_data.get("embedding_text"),
                )
                session.add(node)
            
            # Add edges
            for edge_data in edges:
                edge = IndexingTaskEdge(
                    task_id=self.task_id,
                    source_node_id=edge_data["source"],
                    target_node_id=edge_data["target"],
                    edge_type=edge_data["type"],
                    properties=edge_data.get("properties"),
                )
                session.add(edge)
            
            # Add issues
            for issue_data in issues:
                raw_message = issue_data["message"]
                raw_file_path = issue_data.get("file_path")
                raw_snippet = issue_data.get("code_snippet")
                issue = IndexingTaskIssue(
                    task_id=self.task_id,
                    file_id=file_id,
                    issue_type=issue_data["type"][:100],
                    severity=issue_data.get("severity", IssueSeverity.LOW.value),
                    message=raw_message[:2000] if raw_message else raw_message,
                    file_path=raw_file_path[:2000] if raw_file_path else raw_file_path,
                    line_number=issue_data.get("line_number"),
                    code_snippet=raw_snippet[:5000] if raw_snippet else raw_snippet,
                )
                session.add(issue)
            
            await session.commit()
    
    async def _persist_graph_builder_results(self, builder: GraphBuilder) -> None:
        """
        Persist GraphBuilder results to database.
        
        This handles ALL node types including:
        - Entity nodes (FILE, MODULE, CLASS, FUNCTION, METHOD, VARIABLE, etc.)
        - CONTENT nodes (for embeddings and code storage)
        - VECTOR nodes (embeddings - these go to Qdrant)
        - All edges between nodes
        - All detected issues
        
        Args:
            builder: GraphBuilder with complete analysis results
        """
        # Build content map: entity_node_id -> ContentNode
        content_map = {c.owner_id: c for c in builder.contents}
        
        # Build vector map: content_node_id -> VectorNode
        # VectorNode.owner_id points to content node, not entity node
        vector_by_content_id = {v.owner_id: v for v in builder.vectors}
        
        # Build vector map: entity_node_id -> VectorNode (through content node)
        vector_map = {}
        for content in builder.contents:
            entity_id = content.owner_id
            content_id = content.id
            if content_id in vector_by_content_id:
                vector_map[entity_id] = vector_by_content_id[content_id]
        
        # Group nodes by their file for tracking
        file_node_map = {}  # Maps file path to file node ID
        
        # Prepare all nodes in batches for bulk insert
        node_batch = []
        batch_size = settings.db_batch_size
        
        for node_id, node_info in tqdm(
            builder.nodes.items(),
            desc="Preparing nodes",
            unit="node"
        ):
            content = content_map.get(node_id)
            vector = vector_map.get(node_id)
            
            # Track file nodes for file_id reference
            if node_info.kind.value == "FILE":
                file_node_map[node_info.file] = node_id
            
            # Get code snippet from content node if available
            code_snippet = None
            if content:
                code_snippet = content.code[:20000] if content.code else None
            
            node = IndexingTaskNode(
                task_id=self.task_id,
                file_id=None,
                node_id=node_info.id,
                node_type=node_info.kind.value,
                name=node_info.name[:500] if node_info.name else node_info.name,
                qualified_name=node_info.qname[:1000] if node_info.qname else node_info.qname,
                file_path=node_info.file[:2000] if node_info.file else node_info.file,
                start_line=node_info.span.start_line if node_info.span else None,
                end_line=node_info.span.end_line if node_info.span else None,
                code_snippet=code_snippet,
                docstring=node_info.metadata.get("docstring") if node_info.metadata else None,
                language=node_info.language,
                properties=node_info.metadata,
                embedding_vector=vector.embedding if vector else None,
                embedding_text=content.text_for_embedding if content else None,
            )
            node_batch.append(node)
        
        # Also create CONTENT nodes from builder.contents
        for content in tqdm(builder.contents, desc="Preparing CONTENT nodes", unit="node"):
            # CONTENT node stores full code and docstring
            content_node = IndexingTaskNode(
                task_id=self.task_id,
                file_id=None,
                node_id=content.id,
                node_type="CONTENT",
                name=f"content_{content.owner_qname}"[:500],
                qualified_name=f"{content.owner_qname}.__content__"[:1000],
                file_path=content.file[:2000] if content.file else None,
                start_line=None,
                end_line=None,
                code_snippet=content.code[:20000] if content.code else None,
                docstring=content.docstring[:10000] if content.docstring else None,
                language=content.language,
                properties={
                    "owner_id": content.owner_id,
                    "owner_kind": content.owner_kind.value,
                    "owner_qname": content.owner_qname,
                },
                embedding_vector=vector_by_content_id[content.id].embedding if content.id in vector_by_content_id else None,
                embedding_text=content.text_for_embedding[:20000] if content.text_for_embedding else None,
            )
            node_batch.append(content_node)

        # Bulk insert nodes in batches
        async with DbContext.get_session_async() as session:
            for i in tqdm(range(0, len(node_batch), batch_size), desc="Persisting nodes", unit="batch"):
                batch = node_batch[i:i + batch_size]
                session.add_all(batch)
                await session.commit()

        logger.debug(f"Persisted {len(builder.nodes)} entity nodes + {len(builder.contents)} CONTENT nodes")

        # Prepare all edges for bulk insert
        # Filter out INDEXES edges - VECTOR nodes are not persisted to Neo4j (stored in Qdrant)
        # HAS_CONTENT edges ARE included since CONTENT nodes are now created
        excluded_edge_types = {EdgeType.INDEXES}
        edge_batch = [
            IndexingTaskEdge(
                task_id=self.task_id,
                source_node_id=edge.src_id,
                target_node_id=edge.dst_id,
                edge_type=edge.edge_type.value,
                properties=edge.properties if edge.properties else None,
            )
            for edge in builder.edges
            if edge.edge_type not in excluded_edge_types
        ]
        
        # Prepare all issues for bulk insert
        issue_batch = [
            IndexingTaskIssue(
                task_id=self.task_id,
                file_id=None,
                issue_type=issue.category.value if hasattr(issue, 'category') else "UNKNOWN",
                severity=issue.severity.value if hasattr(issue, 'severity') else IssueSeverity.LOW.value,
                message=issue.message[:2000] if issue.message else None,
                file_path=(issue.file[:2000] if issue.file else None) if hasattr(issue, 'file') else None,
                line_number=issue.span.start_line if issue.span else None,
                code_snippet=(issue.metadata.get("code_snippet") or "")[:5000] if issue.metadata else None,
            )
            for issue in builder.issues
        ]

        # Edges and issues are independent — persist in parallel
        async def persist_edges():
            async with DbContext.get_session_async() as session:
                for i in tqdm(range(0, len(edge_batch), batch_size), desc="Persisting edges", unit="batch"):
                    batch = edge_batch[i:i + batch_size]
                    session.add_all(batch)
                    await session.commit()
            logger.debug(f"Persisted {len(edge_batch)} edges (filtered from {len(builder.edges)} total)")

        async def persist_issues():
            if not issue_batch:
                return
            async with DbContext.get_session_async() as session:
                for i in tqdm(range(0, len(issue_batch), batch_size), desc="Persisting issues", unit="batch"):
                    batch = issue_batch[i:i + batch_size]
                    session.add_all(batch)
                    await session.commit()
            logger.debug(f"Persisted {len(builder.issues)} issues")

        await asyncio.gather(persist_edges(), persist_issues())

    async def _update_file_status(
        self,
        file_id: UUID,
        status: FileProcessingStatus,
        **kwargs
    ) -> None:
        """Update file processing status."""
        async with DbContext.get_session_async() as session:
            from sqlmodel import select
            query = select(IndexingTaskFile).where(IndexingTaskFile.id == file_id)
            result = await session.exec(query)
            file_record = result.one_or_none()
            
            if file_record:
                file_record.status = status.value
                file_record.processed_at = datetime.now(timezone.utc).replace(tzinfo=None)
                
                for key, value in kwargs.items():
                    if hasattr(file_record, key):
                        setattr(file_record, key, value)
                
                session.add(file_record)
                await session.commit()
    
    async def _step_resolve_references(self) -> None:
        """
        Step 4: Verify cross-file reference resolution.

        NOTE: Cross-file references are already resolved during the two-pass
        analysis in _step_parse_files. This step verifies completion and
        extracts file-level dependencies for future incremental runs.
        """
        logger.info(f"Verifying cross-file references for task {self.task_id}")

        # Count resolved imports for verification
        async with DbContext.get_session_async() as session:
            from sqlmodel import select, func

            # Count import edges
            import_query = select(func.count(IndexingTaskEdge.id)).where(
                IndexingTaskEdge.task_id == self.task_id,
                IndexingTaskEdge.edge_type == "IMPORTS"
            )
            result = await session.exec(import_query)
            import_count = result.one() or 0

            logger.info(
                f"Cross-file reference resolution complete: {import_count} import edges created"
            )

        # Extract file dependency graph for future incremental runs
        await self._extract_file_dependencies()
    
    async def _step_detect_issues(self) -> None:
        """Step 5: Detect code quality issues."""
        logger.info(f"Detecting code issues for task {self.task_id}")
        
        # Issues are already detected during parsing
        # This step can run additional cross-file analysis
        
        # Count total issues
        async with DbContext.get_session_async() as session:
            from sqlmodel import select, func
            
            count_query = select(func.count(IndexingTaskIssue.id)).where(
                IndexingTaskIssue.task_id == self.task_id
            )
            result = await session.exec(count_query)
            total_issues = result.one()
            
            await indexing_task_service.update_task_status(
                self.task_id,
                IndexingTaskStatus.ISSUE_DETECTION,
                total_issues=total_issues,
            )
        
        logger.info(f"Detected {total_issues} total issues")
    
    async def _step_clear_old_data(self) -> None:
        """
        Step 6: Clear existing data before syncing.

        For full index: clears current task's data (crash-recovery).
        For incremental: clears ALL of previous task's data from Neo4j/Qdrant.
        Phase 1 savings come from parsing, not sync — sync still pushes everything.
        """
        task = await indexing_task_service.get_task(self.task_id)

        if task.is_incremental and task.previous_task_id:
            await self._clear_old_data_incremental(task)
        else:
            await self._clear_old_data_full()

    async def _clear_old_data_full(self) -> None:
        """Full clear — existing crash-recovery behavior for current task_id."""
        logger.info(f"Clearing old data for task {self.task_id}")

        neo4j_deleted = await self.neo4j_sync.clear_task_data(self.task_id)
        qdrant_deleted = await self.qdrant_sync.clear_task_data(self.task_id)

        logger.info(
            f"Cleared old data for task {self.task_id}: {neo4j_deleted} Neo4j nodes, "
            f"{qdrant_deleted} Qdrant vectors"
        )

    async def _get_changed_file_paths(self) -> List[str]:
        """Get file paths that were changed/deleted/new/renamed in this incremental task."""
        from sqlmodel import select

        async with DbContext.get_session_async() as session:
            query = select(IndexingTaskFile.file_path).where(
                IndexingTaskFile.task_id == self.task_id,
                IndexingTaskFile.change_status.in_([
                    FileChangeStatus.MODIFIED.value,
                    FileChangeStatus.NEW.value,
                    FileChangeStatus.DELETED.value,
                    FileChangeStatus.RENAMED.value,
                ]),
            )
            result = await session.exec(query)
            return list(result.all())

    async def _get_renamed_old_paths(self) -> List[str]:
        """Get the OLD file paths for renamed files (these need deletion from previous task)."""
        from sqlmodel import select

        async with DbContext.get_session_async() as session:
            # Renamed files have their NEW path stored in file_path.
            # The old path is in the previous task's file records.
            # We can find them by looking at files with RENAMED status
            # and checking which paths from the previous task are missing.
            query = select(IndexingTaskFile).where(
                IndexingTaskFile.task_id == self.task_id,
                IndexingTaskFile.change_status == FileChangeStatus.RENAMED.value,
            )
            result = await session.exec(query)
            renamed_files = list(result.all())

            if not renamed_files:
                return []

            # The renamed file's properties should tell us the old path
            old_paths = []
            for f in renamed_files:
                if f.properties and f.properties.get("old_path"):
                    old_paths.append(f.properties["old_path"])
            return old_paths

    async def _clear_old_data_incremental(self, task: IndexingTask) -> None:
        """
        Phase 3 incremental clear — re-tag unchanged nodes in-place,
        delete only changed files' nodes.

        Flow:
        1. Crash-recovery: clear any stale data for current task_id (from prior failed attempt)
        2. Delete changed/deleted files' nodes from previous task in Neo4j
        3. Re-tag unchanged nodes from previous task_id → current task_id in-place
        4. Same for Qdrant: migrate unchanged points, skip changed files
        """
        previous_task_id = task.previous_task_id

        # Step 1: Crash-recovery — clear stale data for current task_id
        # (must happen BEFORE re-tag, since re-tag sets nodes to current task_id)
        logger.info(f"Incremental clear: crash-recovery for task {self.task_id}")
        neo4j_stale = await self.neo4j_sync.clear_task_data(self.task_id)
        qdrant_stale = await self.qdrant_sync.clear_task_data(self.task_id)
        if neo4j_stale or qdrant_stale:
            logger.info(
                f"Cleared stale crash-recovery data: "
                f"{neo4j_stale} Neo4j nodes, {qdrant_stale} Qdrant vectors"
            )

        # Step 2: Get changed file paths
        changed_file_paths = await self._get_changed_file_paths()
        renamed_old_paths = await self._get_renamed_old_paths()
        # Combine: for Neo4j deletion, we need both changed paths and old renamed paths
        all_paths_to_delete = list(set(changed_file_paths + renamed_old_paths))

        logger.info(
            f"Incremental re-tag: {len(all_paths_to_delete)} changed/deleted file paths, "
            f"previous_task={previous_task_id}"
        )

        # Step 3: Neo4j — delete changed files' nodes from previous task
        if all_paths_to_delete:
            neo4j_deleted = await self.neo4j_sync.clear_task_files(
                previous_task_id, all_paths_to_delete
            )
            logger.info(f"Deleted {neo4j_deleted} Neo4j nodes for changed files from previous task")

        # Step 4: Neo4j — re-tag unchanged nodes to new task_id
        neo4j_retagged = await self.neo4j_sync.retag_unchanged_nodes(
            old_task_id=previous_task_id,
            new_task_id=self.task_id,
            changed_file_paths=all_paths_to_delete,
        )
        logger.info(f"Re-tagged {neo4j_retagged} unchanged Neo4j nodes to new task_id")

        # Step 5: Qdrant — migrate unchanged points, skip changed files
        qdrant_migrated = await self.qdrant_sync.retag_unchanged_points(
            old_task_id=previous_task_id,
            new_task_id=self.task_id,
            changed_file_paths=all_paths_to_delete,
        )
        logger.info(f"Migrated {qdrant_migrated} unchanged Qdrant points to new collection")
    
    async def _step_sync_all(self) -> None:
        """Step 7: Sync to Neo4j and Qdrant in parallel."""
        task = await indexing_task_service.get_task(self.task_id)
        logger.info(f"Syncing to Neo4j and Qdrant in parallel for task {self.task_id}")

        async def sync_neo4j():
            logger.info(f"Syncing to Neo4j for task {self.task_id}")
            nodes_synced = await self.neo4j_sync.sync_nodes(
                task_id=self.task_id,
                repo_namespace=task.repo_url,
                batch_size=settings.neo4j_batch_size,
            )
            edges_synced = await self.neo4j_sync.sync_edges(
                task_id=self.task_id,
                batch_size=settings.neo4j_batch_size,
            )
            await indexing_task_service.update_task_status(
                self.task_id,
                IndexingTaskStatus.SYNC_NEO4J,
                total_nodes=nodes_synced,
                total_edges=edges_synced,
            )
            logger.info(f"Synced {nodes_synced} nodes and {edges_synced} edges to Neo4j")

        async def sync_qdrant():
            logger.info(f"Syncing to Qdrant for task {self.task_id}")
            vectors_synced = await self.qdrant_sync.sync_embeddings(
                task_id=self.task_id,
                repo_namespace=task.repo_url,
                batch_size=settings.qdrant_batch_size,
            )
            logger.info(f"Synced {vectors_synced} vectors to Qdrant")

        await asyncio.gather(sync_neo4j(), sync_qdrant())

        # Post-sync graph integrity validation (for incremental runs)
        if task.is_incremental:
            await self._validate_and_repair_graph()

    async def _validate_and_repair_graph(self) -> None:
        """Run graph integrity validation and auto-repair after incremental sync."""
        issues = await self.neo4j_sync.validate_graph_integrity(self.task_id)

        if any(v > 0 for v in issues.values()):
            logger.warning(f"Graph integrity issues detected: {issues}")

            # Auto-repair dangling edges
            if issues.get("dangling_edges", 0) > 0:
                repaired = await self.neo4j_sync.repair_dangling_edges(self.task_id)
                logger.info(f"Auto-repaired {repaired} dangling edges")
        else:
            logger.info("Graph integrity check passed")

        # Update incremental metrics with graph integrity and cache stats
        task = await indexing_task_service.get_task(self.task_id)
        metrics = dict(task.incremental_metrics) if task.incremental_metrics else {}
        metrics["graph_integrity_issues"] = issues

        # Add embedding cache stats if available
        from ..embedding.cached_embedder import CachedEmbedder
        from ..core.service_registry import ServiceRegistry
        embedder = ServiceRegistry.get_embedder()
        if isinstance(embedder, CachedEmbedder):
            cache_stats = embedder.get_stats()
            metrics["embedding_cache_hits"] = cache_stats.get("hits", 0)
            metrics["embedding_cache_misses"] = cache_stats.get("misses", 0)

        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.SYNC_QDRANT,
            incremental_metrics=metrics,
        )

    async def _step_cleanup(self) -> None:
        """Step 8: Cleanup temporary files."""
        logger.info(f"Cleaning up for task {self.task_id}")
        
        task = await indexing_task_service.get_task(self.task_id)
        
        # Remove cloned repository
        if task.clone_path:
            clone_path = Path(task.clone_path)
            if clone_path.exists():
                try:
                    shutil.rmtree(clone_path)
                    logger.info(f"Removed clone directory: {clone_path}")
                except Exception as e:
                    logger.warning(f"Failed to remove clone directory: {e}")
        
        # Clear clone_path in database
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.CLEANUP,
            clone_path=None,
        )

    async def _ensure_clone_cleaned_up(self) -> None:
        """
        Safety-net clone cleanup — runs in finally block after pipeline completes or fails.
        If the CLEANUP step already ran, this is a no-op (clone_path already cleared).
        If the pipeline failed before CLEANUP, this removes the clone directory.
        """
        try:
            task = await indexing_task_service.get_task(self.task_id)
            if task and task.clone_path:
                clone_path = Path(task.clone_path)
                if clone_path.exists():
                    shutil.rmtree(clone_path)
                    logger.info(f"Safety-net cleanup: removed clone directory {clone_path}")
        except Exception as e:
            logger.debug(f"Safety-net clone cleanup failed (non-fatal): {e}")
    
    async def _update_final_stats(self) -> None:
        """Update final statistics after completion."""
        stats = await indexing_task_service.get_task_stats(self.task_id)

        # Collect embedding cache stats for all runs (not just incremental)
        from ..embedding.cached_embedder import CachedEmbedder
        from ..core.service_registry import ServiceRegistry
        embedder = ServiceRegistry.get_embedder()
        cache_stats = {}
        if isinstance(embedder, CachedEmbedder):
            raw_stats = embedder.get_stats()
            cache_stats = {
                "embedding_cache_hits": raw_stats.get("hits", 0),
                "embedding_cache_misses": raw_stats.get("misses", 0),
            }

        # Merge cache stats with existing incremental_metrics
        task = await indexing_task_service.get_task(self.task_id)
        metrics = dict(task.incremental_metrics) if task.incremental_metrics else {}
        metrics.update(cache_stats)

        update_kwargs = {"incremental_metrics": metrics}
        if stats:
            update_kwargs.update({
                "total_nodes": stats["total_nodes"],
                "total_edges": stats["total_edges"],
                "total_issues": stats["total_issues"],
            })

        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.COMPLETED,
            **update_kwargs,
        )
    
    async def _cleanup_previous_task_data(self) -> None:
        """
        Clean up the previous task's data after the current incremental task
        has completed successfully.

        Deletes:
        - Neo4j nodes for the previous task
        - Qdrant collection for the previous task
        - Postgres heavy data (nodes, edges, issues, files, dependencies)

        Preserves:
        - The IndexingTask row itself (needed for chaining: commit_hash,
          incremental_depth, previous_task_id)

        This is safe because:
        - The current task's data is fully synced to all stores
        - The previous task's data is no longer needed by any consumer
        - If this cleanup fails, it's non-fatal — orphaned data is inert
        """
        task = await indexing_task_service.get_task(self.task_id)
        if not task.is_incremental or not task.previous_task_id:
            return

        previous_task_id = task.previous_task_id

        # Neo4j/Qdrant: re-tag already moved unchanged nodes to current task_id,
        # and changed nodes were deleted. Safety-net cleanup for any leftovers.
        try:
            neo4j_deleted = await self.neo4j_sync.clear_task_data(previous_task_id)
            qdrant_deleted = await self.qdrant_sync.clear_task_data(previous_task_id)
            if neo4j_deleted or qdrant_deleted:
                logger.warning(
                    f"Safety-net cleanup found leftover data for previous task {previous_task_id}: "
                    f"{neo4j_deleted} Neo4j nodes, {qdrant_deleted} Qdrant vectors. "
                    f"This may indicate a bug in the re-tag step."
                )
            else:
                logger.info(f"No leftover Neo4j/Qdrant data for previous task {previous_task_id} (expected)")
        except Exception as e:
            logger.warning(
                f"Failed to clean up previous task {previous_task_id} external data: {e}. "
                f"Orphaned data is inert and will not affect queries."
            )

        # Postgres: always clean up previous task's heavy data
        try:
            async with DbContext.get_session_async() as session:
                await session.exec(
                    delete(IndexingTaskNode).where(IndexingTaskNode.task_id == previous_task_id)
                )
                await session.exec(
                    delete(IndexingTaskEdge).where(IndexingTaskEdge.task_id == previous_task_id)
                )
                await session.exec(
                    delete(IndexingTaskIssue).where(IndexingTaskIssue.task_id == previous_task_id)
                )
                await session.exec(
                    delete(IndexingTaskFile).where(IndexingTaskFile.task_id == previous_task_id)
                )
                await session.exec(
                    delete(IndexingTaskFileDependency).where(
                        IndexingTaskFileDependency.task_id == previous_task_id
                    )
                )
                await session.commit()
            logger.info(f"Cleaned up previous task {previous_task_id} Postgres data")
        except Exception as e:
            logger.warning(
                f"Failed to clean up previous task {previous_task_id} Postgres data: {e}. "
                f"Orphaned rows will not affect queries."
            )

    async def _trigger_agents_analysis(self) -> None:
        """
        Trigger agents analysis in the Agent Service.
        
        """
        try:
            # Get task details
            task = await indexing_task_service.get_task(self.task_id)
            if not task:
                logger.warning(f"Cannot trigger analysis: task {self.task_id} not found")
                return
            
            logger.info(f"Triggering analysis for task {self.task_id}")
            
            # Import client
            from ..clients.agent_service_client import agent_service_client
            
            # Make the HTTP call
            response = await agent_service_client.trigger_agents_analysis(
                task_id=self.task_id,
                user_id=task.user_id,
                repo_namespace=task.repo_name
            )
            
            if response:
                logger.info(
                    f"Analysis triggered successfully for task {self.task_id}: "
                    f"analysis_run_id={response.get('id')}"
                )
            else:
                logger.warning(f"Failed to trigger analysis for task {self.task_id}")
        
        except Exception as e:
            # Log error but don't raise - indexing is already complete
            logger.error(f"Failed to trigger analysis for task {self.task_id}: {e}", exc_info=True)

