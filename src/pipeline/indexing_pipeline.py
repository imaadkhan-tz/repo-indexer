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
from typing import Dict, List, Optional, Tuple, Any
from uuid import UUID
from tqdm import tqdm

from sqlmodel import delete

from ..db.context import DbContext
from ..entities import (
    IndexingTask,
    IndexingTaskStatus,
    IndexingTaskFile,
    FileProcessingStatus,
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
from ..core.service_registry import ServiceRegistry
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
        
        # Get shared service instances from registry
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
            steps = [
                (IndexingTaskStatus.CLONING, self._step_clone, 10),
                (IndexingTaskStatus.FILE_DISCOVERY, self._step_discover_files, 20),
                (IndexingTaskStatus.PARSING, self._step_parse_files, 60),
                (IndexingTaskStatus.CROSS_REFERENCE, self._step_resolve_references, 70),
                (IndexingTaskStatus.ISSUE_DETECTION, self._step_detect_issues, 75),
                (IndexingTaskStatus.CLEARING_OLD_DATA, self._step_clear_old_data, 78),
                (IndexingTaskStatus.SYNC_NEO4J, self._step_sync_neo4j, 85),
                (IndexingTaskStatus.SYNC_QDRANT, self._step_sync_qdrant, 95),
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
                    progress_percent=progress - 10,  # Start of step
                )
                
                # Execute step
                try:
                    await step_fn()
                except Exception as e:
                    logger.exception(f"Step {status.value} failed: {e}")
                    await self._handle_step_error(status, e)
                    return False
                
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
    
    def _get_resume_step(self, task: IndexingTask) -> str:
        """Determine which step to resume from."""
        # If pending, start from beginning
        if task.status == IndexingTaskStatus.PENDING.value:
            return IndexingTaskStatus.CLONING.value
        
        # If failed, resume from error step
        if task.status == IndexingTaskStatus.FAILED.value:
            return task.error_step or IndexingTaskStatus.CLONING.value
        
        # Otherwise, resume from current step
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
        
        # Update task with clone path
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.CLONING,
            clone_path=str(clone_path),
        )
        
        logger.info(f"Repository cloned to {clone_path}")
    
    async def _step_discover_files(self) -> None:
        """Step 2: Discover and register source files."""
        logger.info(f"Discovering files for task {self.task_id}")
        
        await self._clear_existing_task_files()
        
        task = await indexing_task_service.get_task(self.task_id)
        clone_path = Path(task.clone_path)
        
        # Detect languages and find source files
        detected_files, detected_languages = await self.code_analyzer.discover_files(clone_path)
        
        # Prepare all file records for bulk insert
        file_records = [
            IndexingTaskFile(
                task_id=self.task_id,
                file_path=file_info["path"],
                language=file_info["language"],
                file_size=file_info.get("size"),
                file_hash=file_info.get("hash"),
                status=FileProcessingStatus.PENDING.value,
            )
            for file_info in detected_files
        ]
        
        # Bulk insert files in batches
        from ..utils.settings import settings
        batch_size = settings.db_batch_size
        async with DbContext.get_session_async() as session:
            for i in tqdm(range(0, len(file_records), batch_size), desc="Registering files", unit="batch"):
                batch = file_records[i:i + batch_size]
                session.add_all(batch)
                await session.commit()
        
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
        """
        logger.info(f"Parsing files for task {self.task_id}")
        
        await self._clear_postgres_graph_data()

        task = await indexing_task_service.get_task(self.task_id)
        clone_path = Path(task.clone_path)
        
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
        file_record_map = {}  # Map path -> file record for status updates
        
        for file_record in files:
            file_path = clone_path / file_record.file_path
            file_info_list.append({
                "path": file_record.file_path,
                "absolute_path": str(file_path),
                "language": file_record.language,
            })
            file_record_map[file_record.file_path] = file_record
        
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
                node = IndexingTaskNode(
                    task_id=self.task_id,
                    file_id=file_id,
                    node_id=node_data["id"],
                    node_type=node_data["type"],
                    name=node_data["name"],
                    qualified_name=node_data.get("qualified_name"),
                    file_path=node_data.get("file_path"),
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
                issue = IndexingTaskIssue(
                    task_id=self.task_id,
                    file_id=file_id,
                    issue_type=issue_data["type"],
                    severity=issue_data.get("severity", IssueSeverity.LOW.value),
                    message=issue_data["message"],
                    file_path=issue_data.get("file_path"),
                    line_number=issue_data.get("line_number"),
                    code_snippet=issue_data.get("code_snippet"),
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
                code_snippet = content.code[:10000] if content.code else None
            
            node = IndexingTaskNode(
                task_id=self.task_id,
                file_id=None,
                node_id=node_info.id,
                node_type=node_info.kind.value,
                name=node_info.name[:500] if node_info.name else node_info.name,
                qualified_name=node_info.qname[:1000] if node_info.qname else node_info.qname,
                file_path=node_info.file,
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
                file_path=content.file,
                start_line=None,
                end_line=None,
                code_snippet=content.code,  # Full code, no truncation
                docstring=content.docstring,  # Full docstring, no truncation
                language=content.language,
                properties={
                    "owner_id": content.owner_id,
                    "owner_kind": content.owner_kind.value,
                    "owner_qname": content.owner_qname,
                },
                embedding_vector=vector_by_content_id[content.id].embedding if content.id in vector_by_content_id else None,
                embedding_text=content.text_for_embedding,  # Full text, no truncation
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
        
        # Bulk insert edges in batches
        async with DbContext.get_session_async() as session:
            for i in tqdm(range(0, len(edge_batch), batch_size), desc="Persisting edges", unit="batch"):
                batch = edge_batch[i:i + batch_size]
                session.add_all(batch)
                await session.commit()
        
        logger.debug(f"Persisted {len(edge_batch)} edges (filtered from {len(builder.edges)} total)")
            
        # Prepare all issues for bulk insert
        issue_batch = [
            IndexingTaskIssue(
                task_id=self.task_id,
                file_id=None,
                issue_type=issue.category.value if hasattr(issue, 'category') else "UNKNOWN",
                severity=issue.severity.value if hasattr(issue, 'severity') else IssueSeverity.LOW.value,
                message=issue.message,
                file_path=issue.file if hasattr(issue, 'file') else None,
                line_number=issue.span.start_line if issue.span else None,
                code_snippet=issue.metadata.get("code_snippet") if issue.metadata else None,
            )
            for issue in builder.issues
        ]
        
        # Bulk insert issues in batches
        if issue_batch:
            async with DbContext.get_session_async() as session:
                for i in tqdm(range(0, len(issue_batch), batch_size), desc="Persisting issues", unit="batch"):
                    batch = issue_batch[i:i + batch_size]
                    session.add_all(batch)
                    await session.commit()
        
        logger.debug(f"Persisted {len(builder.issues)} issues")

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
            result = await session.execute(query)
            file_record = result.scalar_one_or_none()
            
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
        analysis in _step_parse_files. This step just verifies completion.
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
            result = await session.execute(import_query)
            import_count = result.scalar_one() or 0
            
            logger.info(
                f"Cross-file reference resolution complete: {import_count} import edges created"
            )
    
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
            result = await session.execute(count_query)
            total_issues = result.scalar_one()
            
            await indexing_task_service.update_task_status(
                self.task_id,
                IndexingTaskStatus.ISSUE_DETECTION,
                total_issues=total_issues,
            )
        
        logger.info(f"Detected {total_issues} total issues")
    
    async def _step_clear_old_data(self) -> None:
        """
        Step 6: Clear existing data before re-indexing.

        This prevents duplicate data when re-indexing the same task.
        Clears both Neo4j graph nodes/edges and Qdrant vectors for this task_id.
        """
        logger.info(f"Clearing old data for task {self.task_id}")

        # Clear Neo4j graph data by task_id
        neo4j_deleted = await self.neo4j_sync.clear_task_data(self.task_id)

        # Clear Qdrant vector data by task_id
        qdrant_deleted = await self.qdrant_sync.clear_task_data(self.task_id)

        logger.info(
            f"Cleared old data for task {self.task_id}: {neo4j_deleted} Neo4j nodes, "
            f"{qdrant_deleted} Qdrant vectors"
        )
    
    async def _step_sync_neo4j(self) -> None:
        """Step 7: Sync nodes and edges to Neo4j (isolated by task_id)."""
        logger.info(f"Syncing to Neo4j for task {self.task_id}")

        # Get task for repo metadata
        task = await indexing_task_service.get_task(self.task_id)
        
        # Sync nodes in batches
        nodes_synced = await self.neo4j_sync.sync_nodes(
            task_id=self.task_id,
            repo_namespace=task.repo_url,
            batch_size=settings.neo4j_batch_size,
        )
        
        # Sync edges in batches
        edges_synced = await self.neo4j_sync.sync_edges(
            task_id=self.task_id,
            batch_size=settings.neo4j_batch_size,
        )
        
        # Update stats
        await indexing_task_service.update_task_status(
            self.task_id,
            IndexingTaskStatus.SYNC_NEO4J,
            total_nodes=nodes_synced,
            total_edges=edges_synced,
        )
        
        logger.info(f"Synced {nodes_synced} nodes and {edges_synced} edges to Neo4j")
    
    async def _step_sync_qdrant(self) -> None:
        """Step 8: Sync embeddings to Qdrant (isolated by task_id)."""
        logger.info(f"Syncing to Qdrant for task {self.task_id}")

        # Get task for repo metadata
        task = await indexing_task_service.get_task(self.task_id)
        
        # Sync embeddings in batches
        vectors_synced = await self.qdrant_sync.sync_embeddings(
            task_id=self.task_id,
            repo_namespace=task.repo_url,
            batch_size=settings.qdrant_batch_size,
        )
        
        logger.info(f"Synced {vectors_synced} vectors to Qdrant")
    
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
    
    async def _update_final_stats(self) -> None:
        """Update final statistics after completion."""
        stats = await indexing_task_service.get_task_stats(self.task_id)
        
        if stats:
            await indexing_task_service.update_task_status(
                self.task_id,
                IndexingTaskStatus.COMPLETED,
                total_nodes=stats["total_nodes"],
                total_edges=stats["total_edges"],
                total_issues=stats["total_issues"],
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

