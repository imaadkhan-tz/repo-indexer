"""
Storage synchronization for Neo4j and Qdrant.

Handles batched syncing of nodes, edges, and embeddings
from PostgreSQL to the target storage systems.
"""
import asyncio
import logging
from typing import List, Optional
from uuid import UUID, uuid5, NAMESPACE_DNS
from tqdm import tqdm

from sqlmodel import select, and_

from ..db.context import DbContext
from ..entities import IndexingTaskNode, IndexingTaskEdge
from ..utils.settings import settings

logger = logging.getLogger(__name__)



class Neo4jSync:
    """
    Syncs nodes and edges to Neo4j graph database.

    Reads from PostgreSQL intermediate tables and pushes
    to Neo4j in batches, updating sync status as it goes.
    """
    
    def __init__(self):
        """Initialize Neo4j sync."""
        self._driver = None
        self._indexes_ensured = False

    def _get_driver(self):
        """Get or create Neo4j driver."""
        if self._driver is None:
            if not settings.neo4j_password:
                raise ValueError("NEO4J_PASSWORD is required but not set")
            try:
                from neo4j import GraphDatabase
                self._driver = GraphDatabase.driver(
                    settings.neo4j_uri,
                    auth=(settings.neo4j_user, settings.neo4j_password),
                    max_transaction_retry_time=settings.neo4j_max_transaction_retry_time,
                    connection_acquisition_timeout=settings.neo4j_connection_acquisition_timeout,
                    max_connection_pool_size=settings.neo4j_max_connection_pool_size,
                    max_connection_lifetime=3600,
                    liveness_check_timeout=60,
                )
            except Exception as e:
                logger.error(f"Failed to connect to Neo4j: {e}")
                raise
            self._ensure_indexes()
        return self._driver

    def _ensure_indexes(self):
        """Create Neo4j indexes on Node label (idempotent, runs once per app lifetime).

        Also drops the legacy ``node_id_unique`` constraint that enforces
        uniqueness on ``Node.id`` alone — our MERGE key is now ``(id, task_id)``
        so the same node ID may exist under different tasks.
        """
        if self._indexes_ensured:
            return
        try:
            with self._driver.session(database=settings.neo4j_database) as session:
                # ── Drop legacy unique constraint on Node.id ──
                # It conflicts with per-task isolation (same id, different task_id).
                try:
                    session.run("DROP CONSTRAINT node_id_unique IF EXISTS")
                    logger.info("Dropped legacy node_id_unique constraint")
                except Exception:
                    pass  # constraint may not exist — that's fine

                # ── Create composite unique constraint on (id, task_id) ──
                session.run(
                    "CREATE CONSTRAINT node_id_task_unique IF NOT EXISTS "
                    "FOR (n:Node) REQUIRE (n.id, n.task_id) IS UNIQUE"
                )

                # ── Single-property indexes for query performance ──
                session.run("CREATE INDEX node_task_id IF NOT EXISTS FOR (n:Node) ON (n.task_id)")
                session.run("CREATE INDEX node_file_path IF NOT EXISTS FOR (n:Node) ON (n.file_path)")
            self._indexes_ensured = True
            logger.info("Neo4j indexes ensured (composite unique on id+task_id, task_id, file_path)")
        except Exception as e:
            logger.warning(f"Failed to create Neo4j indexes: {e}")
    
    async def sync_nodes(
        self,
        task_id: UUID,
        repo_namespace: Optional[str] = None,
        batch_size: int = 500,
    ) -> int:
        """
        Sync nodes to Neo4j.

        Data is isolated by task_id (primary key for isolation).
        repo_namespace is stored as metadata for reference.

        Args:
            task_id: Task UUID (used for data isolation)
            repo_namespace: Repository namespace (stored as metadata)
            batch_size: Number of nodes per batch

        Returns:
            Number of nodes synced
        """
        total_synced = 0
        
        # Get total count for progress bar
        async with DbContext.get_session_async() as session:
            count_query = select(IndexingTaskNode).where(
                and_(
                    IndexingTaskNode.task_id == task_id,
                    IndexingTaskNode.pushed_to_neo4j == False
                )
            )
            result = await session.exec(count_query)
            total_nodes = len(list(result.all()))
        
        with tqdm(total=total_nodes, desc="Syncing nodes to Neo4j", unit="node") as pbar:
            while True:
                # Get batch of unsynced nodes
                async with DbContext.get_session_async() as session:
                    query = select(IndexingTaskNode).where(
                        and_(
                            IndexingTaskNode.task_id == task_id,
                            IndexingTaskNode.pushed_to_neo4j == False
                        )
                    ).limit(batch_size)
                    
                    result = await session.exec(query)
                    nodes = list(result.all())
                    
                    if not nodes:
                        break
                    
                    # Push to Neo4j
                    try:
                        await self._push_nodes_batch(nodes, task_id, repo_namespace)
                        
                        # Mark as synced
                        for node in nodes:
                            node.pushed_to_neo4j = True
                            session.add(node)
                        
                        await session.commit()
                        total_synced += len(nodes)
                        pbar.update(len(nodes))
                        
                        logger.debug(f"Synced batch of {len(nodes)} nodes")
                        
                    except Exception as e:
                        logger.error(f"Failed to sync nodes batch: {e}")
                        raise
        
        return total_synced
    
    async def _push_nodes_batch(
        self,
        nodes: List[IndexingTaskNode],
        task_id: UUID,
        repo_namespace: Optional[str] = None,
    ) -> None:
        """Push a batch of nodes to Neo4j using UNWIND for better performance."""
        loop = asyncio.get_running_loop()
        task_id_str = str(task_id)

        def do_push():
            driver = self._get_driver()

            with driver.session(database=settings.neo4j_database) as session:
                # Prepare all nodes data
                nodes_data = []
                for node in nodes:
                    props = {
                        "id": node.node_id,
                        "name": node.name,
                        "qualified_name": node.qualified_name,
                        "file_path": node.file_path,
                        "start_line": node.start_line,
                        "end_line": node.end_line,
                        "language": node.language,
                        "task_id": task_id_str,  # Primary isolation key
                        "repo_namespace": repo_namespace,  # Metadata for reference
                        "node_type": node.node_type,
                    }
                    
                    # Add docstring for entity nodes (used by 6 MCP tools)
                    if node.docstring:
                        props["docstring"] = node.docstring

                    # CONTENT nodes keep full code_snippet (primary source for get_source_code)
                    # Entity nodes skip code_snippet and embedding_text — not read by MCP tools
                    if node.node_type == "CONTENT" and node.code_snippet:
                        props["code_snippet"] = node.code_snippet

                    if node.properties:
                        for key, value in node.properties.items():
                            if isinstance(value, (str, int, float, bool)):
                                props[key] = value
                    
                    nodes_data.append(props)
                
                # Use UNWIND + CREATE for bulk insert (faster than MERGE since
                # CLEARING_OLD_DATA already removed any existing nodes for this task_id).
                # Falls back to MERGE if CREATE hits a constraint violation (crash recovery edge case).
                try:
                    # Single UNWIND across all node types — use forEach to add type-specific labels
                    query = """
                        UNWIND $nodes AS nodeData
                        CREATE (n:Node {id: nodeData.id, task_id: nodeData.task_id})
                        SET n += nodeData
                        WITH n, nodeData.node_type AS ntype
                        CALL apoc.create.addLabels(n, [ntype]) YIELD node
                        RETURN count(node) as created
                    """
                    try:
                        session.run(query, nodes=nodes_data)  # type: ignore
                    except Exception:
                        # APOC not available — fall back to per-type grouping with CREATE
                        nodes_by_type = {}
                        for node_data in nodes_data:
                            nt = node_data['node_type']
                            if nt not in nodes_by_type:
                                nodes_by_type[nt] = []
                            nodes_by_type[nt].append(node_data)

                        for node_type, type_nodes in nodes_by_type.items():
                            create_query = f"""
                                UNWIND $nodes AS nodeData
                                CREATE (n:{node_type}:Node)
                                SET n += nodeData
                            """
                            session.run(create_query, nodes=type_nodes)  # type: ignore

                except Exception as e:
                    # CREATE failed (e.g. constraint violation from crash recovery) — fall back to MERGE
                    logger.warning(f"Bulk CREATE failed, falling back to MERGE: {e}")
                    nodes_by_type = {}
                    for node_data in nodes_data:
                        nt = node_data['node_type']
                        if nt not in nodes_by_type:
                            nodes_by_type[nt] = []
                        nodes_by_type[nt].append(node_data)

                    for node_type, type_nodes in nodes_by_type.items():
                        merge_query = f"""
                            UNWIND $nodes AS nodeData
                            MERGE (n:{node_type} {{id: nodeData.id, task_id: nodeData.task_id}})
                            SET n += nodeData, n:Node
                        """
                        session.run(merge_query, nodes=type_nodes)  # type: ignore
        
        await loop.run_in_executor(None, do_push)
    
    async def sync_edges(
        self,
        task_id: UUID,
        batch_size: int = 1000,
    ) -> int:
        """
        Sync edges to Neo4j.
        
        Args:
            task_id: Task UUID
            batch_size: Number of edges per batch
            
        Returns:
            Number of edges synced
        """
        total_synced = 0
        
        # Get total count for progress bar
        async with DbContext.get_session_async() as session:
            count_query = select(IndexingTaskEdge).where(
                and_(
                    IndexingTaskEdge.task_id == task_id,
                    IndexingTaskEdge.pushed_to_neo4j == False
                )
            )
            result = await session.exec(count_query)
            total_edges = len(list(result.all()))
        
        with tqdm(total=total_edges, desc="Syncing edges to Neo4j", unit="edge") as pbar:
            while True:
                # Get batch of unsynced edges
                async with DbContext.get_session_async() as session:
                    query = select(IndexingTaskEdge).where(
                        and_(
                            IndexingTaskEdge.task_id == task_id,
                            IndexingTaskEdge.pushed_to_neo4j == False
                        )
                    ).limit(batch_size)
                    
                    result = await session.exec(query)
                    edges = list(result.all())
                    
                    if not edges:
                        break
                    
                    # Push to Neo4j
                    try:
                        await self._push_edges_batch(edges, task_id)

                        # Mark as synced
                        for edge in edges:
                            edge.pushed_to_neo4j = True
                            session.add(edge)
                        
                        await session.commit()
                        total_synced += len(edges)
                        pbar.update(len(edges))
                        
                        logger.debug(f"Synced batch of {len(edges)} edges")
                        
                    except Exception as e:
                        logger.error(f"Failed to sync edges batch: {e}")
                        raise
        
        return total_synced
    
    async def _push_edges_batch(self, edges: List[IndexingTaskEdge], task_id: UUID) -> None:
        """Push a batch of edges to Neo4j using UNWIND for better performance."""
        loop = asyncio.get_running_loop()
        task_id_str = str(task_id)

        def do_push():
            driver = self._get_driver()

            with driver.session(database=settings.neo4j_database) as session:
                # Group edges by type for bulk processing
                edges_by_type = {}
                for edge in edges:
                    edge_type = edge.edge_type
                    if edge_type not in edges_by_type:
                        edges_by_type[edge_type] = []

                    edges_by_type[edge_type].append({
                        "source_id": edge.source_node_id,
                        "target_id": edge.target_node_id,
                        "props": edge.properties or {}
                    })

                # Create edges in bulk per type — scoped to current task's nodes.
                # Use CREATE instead of MERGE (faster — CLEARING_OLD_DATA already wiped stale data).
                # Falls back to MERGE on constraint violation (crash recovery edge case).
                for edge_type, edge_list in edges_by_type.items():
                    create_query = f"""
                        UNWIND $edges AS edgeData
                        MATCH (a:Node {{id: edgeData.source_id, task_id: $task_id}})
                        MATCH (b:Node {{id: edgeData.target_id, task_id: $task_id}})
                        CREATE (a)-[r:{edge_type}]->(b)
                        SET r += edgeData.props
                    """
                    merge_query = f"""
                        UNWIND $edges AS edgeData
                        MATCH (a:Node {{id: edgeData.source_id, task_id: $task_id}})
                        MATCH (b:Node {{id: edgeData.target_id, task_id: $task_id}})
                        MERGE (a)-[r:{edge_type}]->(b)
                        SET r += edgeData.props
                    """

                    chunk_size = 1000
                    for i in range(0, len(edge_list), chunk_size):
                        chunk = edge_list[i:i + chunk_size]
                        try:
                            session.run(create_query, edges=chunk, task_id=task_id_str)  # type: ignore
                        except Exception:
                            logger.warning(f"CREATE failed for {edge_type} edges, falling back to MERGE")
                            session.run(merge_query, edges=chunk, task_id=task_id_str)  # type: ignore

        await loop.run_in_executor(None, do_push)
    
    async def clear_task_data(self, task_id: UUID) -> int:
        """
        Clear all existing nodes and edges for a specific indexing task.

        This prevents duplicate data when re-indexing.

        Args:
            task_id: Task UUID (primary isolation key)

        Returns:
            Number of nodes deleted
        """
        loop = asyncio.get_running_loop()
        task_id_str = str(task_id)

        def do_clear():
            driver = self._get_driver()

            with driver.session(database=settings.neo4j_database) as session:
                # Count existing nodes (use Node label to leverage task_id index)
                count_result = session.run(
                    "MATCH (n:Node {task_id: $task_id}) RETURN count(n) as count",
                    {"task_id": task_id_str}
                )
                result_record = count_result.single()
                node_count = result_record["count"] if result_record else 0

                if node_count > 0:
                    # Delete all nodes with task_id (DETACH DELETE removes edges too)
                    session.run(
                        "MATCH (n:Node {task_id: $task_id}) DETACH DELETE n",
                        {"task_id": task_id_str}
                    )
                    logger.info(f"Cleared {node_count} Neo4j nodes for task {task_id}")
                    return node_count
                else:
                    logger.info(f"No existing Neo4j nodes for task {task_id}")
                    return 0

        return await loop.run_in_executor(None, do_clear)
    
    async def validate_graph_integrity(self, task_id: UUID) -> dict:
        """
        Validate Neo4j graph integrity after sync.
        Returns counts of issues found.
        """
        loop = asyncio.get_running_loop()
        task_id_str = str(task_id)

        def do_validate():
            driver = self._get_driver()
            issues = {}

            with driver.session(database=settings.neo4j_database) as session:
                # Check for dangling edges (edges where target doesn't belong to this task)
                result = session.run("""
                    MATCH (a:Node {task_id: $task_id})-[r]->(b)
                    WHERE b.task_id IS NULL OR b.task_id <> $task_id
                    RETURN count(r) as dangling_edges
                """, {"task_id": task_id_str})
                record = result.single()
                issues["dangling_edges"] = record["dangling_edges"] if record else 0

                # Check for orphaned nodes (no relationships at all)
                result = session.run("""
                    MATCH (n:Node {task_id: $task_id})
                    WHERE NOT (n)--()
                    RETURN count(n) as orphaned_nodes
                """, {"task_id": task_id_str})
                record = result.single()
                issues["orphaned_nodes"] = record["orphaned_nodes"] if record else 0

            return issues

        return await loop.run_in_executor(None, do_validate)

    async def repair_dangling_edges(self, task_id: UUID) -> int:
        """Delete edges pointing to nodes outside this task. Returns count deleted."""
        loop = asyncio.get_running_loop()
        task_id_str = str(task_id)

        def do_repair():
            driver = self._get_driver()
            with driver.session(database=settings.neo4j_database) as session:
                result = session.run("""
                    MATCH (a:Node {task_id: $task_id})-[r]->(b)
                    WHERE b.task_id IS NULL OR b.task_id <> $task_id
                    DELETE r
                    RETURN count(r) as deleted
                """, {"task_id": task_id_str})
                record = result.single()
                return record["deleted"] if record else 0

        return await loop.run_in_executor(None, do_repair)

    async def clear_task_files(self, task_id: UUID, file_paths: List[str]) -> int:
        """
        Delete Neo4j nodes for specific files within a task (batched).
        file_paths are relative paths matching what's stored in Neo4j.
        Uses the node_file_path index for efficient lookups.
        """
        loop = asyncio.get_running_loop()
        task_id_str = str(task_id)

        def do_clear():
            driver = self._get_driver()

            with driver.session(database=settings.neo4j_database) as session:
                result = session.run(
                    """
                    UNWIND $file_paths AS fp
                    MATCH (n:Node {task_id: $task_id, file_path: fp})
                    WITH n, n.id AS nid
                    DETACH DELETE n
                    RETURN count(nid) as deleted
                    """,
                    {"task_id": task_id_str, "file_paths": file_paths}
                )
                record = result.single()
                return record["deleted"] if record else 0

        return await loop.run_in_executor(None, do_clear)

    async def retag_unchanged_nodes(
        self,
        old_task_id: UUID,
        new_task_id: UUID,
        changed_file_paths: List[str],
    ) -> int:
        """
        Re-tag unchanged nodes from old_task_id to new_task_id in-place.
        Nodes belonging to changed_file_paths are excluded (they'll be deleted separately).
        """
        loop = asyncio.get_running_loop()
        old_str = str(old_task_id)
        new_str = str(new_task_id)

        def do_retag():
            driver = self._get_driver()

            with driver.session(database=settings.neo4j_database) as session:
                # Always exclude REPOSITORY nodes from re-tag — each task creates
                # its own REPOSITORY node (id includes task_id in hash), so re-tagging
                # the old one would create duplicates. Delete old REPOSITORY nodes instead.
                session.run(
                    """
                    MATCH (n:Node {task_id: $old_task_id})
                    WHERE n.node_type = "REPOSITORY"
                    DETACH DELETE n
                    """,
                    {"old_task_id": old_str}
                )

                if changed_file_paths:
                    result = session.run(
                        """
                        MATCH (n:Node {task_id: $old_task_id})
                        WHERE NOT n.file_path IN $changed_file_paths
                        SET n.task_id = $new_task_id
                        RETURN count(n) as updated
                        """,
                        {
                            "old_task_id": old_str,
                            "new_task_id": new_str,
                            "changed_file_paths": changed_file_paths,
                        }
                    )
                else:
                    # No changed files — retag everything
                    result = session.run(
                        """
                        MATCH (n:Node {task_id: $old_task_id})
                        SET n.task_id = $new_task_id
                        RETURN count(n) as updated
                        """,
                        {"old_task_id": old_str, "new_task_id": new_str}
                    )
                record = result.single()
                return record["updated"] if record else 0

        return await loop.run_in_executor(None, do_retag)

    def close(self):
        """Close the Neo4j driver."""
        if self._driver:
            self._driver.close()
            self._driver = None


class QdrantSync:
    """
    Syncs embeddings to Qdrant vector database.
    
    Reads from PostgreSQL intermediate tables and pushes
    to Qdrant in batches, updating sync status as it goes.
    """
    
    def __init__(self):
        """Initialize Qdrant sync."""
        self._client = None
    
    def _get_client(self):
        """Get or create Qdrant client."""
        if self._client is None:
            try:
                from qdrant_client import QdrantClient
                self._client = QdrantClient(
                    host=settings.qdrant_host,
                    port=settings.qdrant_port
                )
            except Exception as e:
                logger.error(f"Failed to connect to Qdrant: {e}")
                raise
        return self._client

    def _base_collection_name(self) -> str:
        """Return sanitized base collection name compatible with poc-ref."""
        base = (settings.qdrant_collection_name or "code_embeddings").strip()
        return base or "code_embeddings"

    def _get_collection_name(self, task_id: UUID) -> str:
        """Build collection name using task_id for isolation."""
        base = self._base_collection_name()
        # Use task_id string (without dashes for cleaner collection names)
        task_id_slug = str(task_id).replace("-", "")
        return f"{base}_{task_id_slug}"

    def _ensure_collection(self, collection_name: str) -> None:
        """Create the collection if it is missing, with payload indexes."""
        from qdrant_client.models import Distance, VectorParams, PayloadSchemaType

        client = self._get_client()
        collections = client.get_collections().collections
        if any(c.name == collection_name for c in collections):
            return

        client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(
                size=settings.embedding_dimension,
                distance=Distance.COSINE,
            ),
        )
        logger.info(f"Created Qdrant collection: {collection_name}")

        # Add payload indexes for efficient filtering
        for field_name in ("task_id", "file_path", "node_type"):
            client.create_payload_index(
                collection_name=collection_name,
                field_name=field_name,
                field_schema=PayloadSchemaType.KEYWORD,
            )
    
    async def sync_embeddings(
        self,
        task_id: UUID,
        repo_namespace: Optional[str] = None,
        batch_size: int = 100,
    ) -> int:
        """
        Sync embeddings to Qdrant.

        Data is isolated by task_id (separate collection per task).
        repo_namespace is stored in payload as metadata for reference.

        Args:
            task_id: Task UUID (used for collection isolation)
            repo_namespace: Repository namespace (stored as metadata)
            batch_size: Number of vectors per batch

        Returns:
            Number of vectors synced
        """
        total_synced = 0
        
        # Get total count for progress bar
        async with DbContext.get_session_async() as session:
            count_query = select(IndexingTaskNode).where(
                and_(
                    IndexingTaskNode.task_id == task_id,
                    IndexingTaskNode.pushed_to_qdrant == False,
                    IndexingTaskNode.embedding_vector != None
                )
            )
            result = await session.exec(count_query)
            total_vectors = len(list(result.all()))
        
        with tqdm(total=total_vectors, desc="Syncing embeddings to Qdrant", unit="vector") as pbar:
            while True:
                # Get batch of unsynced nodes with embeddings
                async with DbContext.get_session_async() as session:
                    query = select(IndexingTaskNode).where(
                        and_(
                            IndexingTaskNode.task_id == task_id,
                            IndexingTaskNode.pushed_to_qdrant == False,
                            IndexingTaskNode.embedding_vector != None
                        )
                    ).limit(batch_size)
                    
                    result = await session.exec(query)
                    nodes = list(result.all())
                    
                    if not nodes:
                        break
                    
                    # Push to Qdrant
                    try:
                        await self._push_embeddings_batch(nodes, task_id, repo_namespace)
                        
                        # Mark as synced
                        for node in nodes:
                            node.pushed_to_qdrant = True
                            session.add(node)
                        
                        await session.commit()
                        total_synced += len(nodes)
                        pbar.update(len(nodes))
                        
                        logger.debug(f"Synced batch of {len(nodes)} embeddings")
                        
                    except Exception as e:
                        logger.error(f"Failed to sync embeddings batch: {e}")
                        raise
        
        return total_synced
    
    async def _push_embeddings_batch(
        self,
        nodes: List[IndexingTaskNode],
        task_id: UUID,
        repo_namespace: Optional[str] = None,
    ) -> None:
        """Push a batch of embeddings to Qdrant with optimized bulk upload."""
        from qdrant_client.models import PointStruct

        loop = asyncio.get_running_loop()
        collection_name = self._get_collection_name(task_id)
        task_id_str = str(task_id)

        def do_push():
            client = self._get_client()
            self._ensure_collection(collection_name)

            # Prepare all points at once
            points = []
            for node in nodes:
                if not node.embedding_vector:
                    continue

                # Convert node_id string to UUID for Qdrant
                # Use uuid5 to deterministically convert string IDs to UUIDs
                node_uuid = uuid5(NAMESPACE_DNS, node.node_id)

                # Prepare metadata - store full content for agent access
                metadata = {
                    "node_id": node.node_id,  # Keep original as string in metadata
                    "node_type": node.node_type,
                    "name": node.name,
                    "qualified_name": node.qualified_name or "",
                    "file_path": node.file_path or "",
                    "language": node.language or "",
                    "task_id": task_id_str,  # Primary isolation key
                    "repo_namespace": repo_namespace or "",  # Metadata for reference
                }

                # Truncated previews — MCP tools only display these lengths
                if node.embedding_text:
                    metadata["text"] = node.embedding_text[:500]

                if node.code_snippet:
                    metadata["code_snippet"] = node.code_snippet[:500]

                if node.docstring:
                    metadata["docstring"] = node.docstring[:200]

                point = PointStruct(
                    id=node_uuid,  # Use UUID instead of string
                    vector=node.embedding_vector,
                    payload=metadata
                )
                points.append(point)

            # Upload all points in one batch - Qdrant handles large batches well
            if points:
                client.upsert(
                    collection_name=collection_name,
                    points=points,
                    wait=True  # Wait for persistence to prevent data loss on crash
                )

        await loop.run_in_executor(None, do_push)
    
    async def clear_task_data(self, task_id: UUID) -> int:
        """
        Clear all existing vectors for a specific indexing task.

        Deletes the entire task-specific collection.

        Args:
            task_id: Task UUID (primary isolation key)

        Returns:
            Number of vectors deleted
        """
        client = self._get_client()
        collection_name = self._get_collection_name(task_id)

        try:
            # Get collection info to count points
            collections = client.get_collections().collections

            if any(c.name == collection_name for c in collections):
                collection_info = client.get_collection(collection_name)
                point_count = collection_info.points_count if collection_info.points_count else 0

                if point_count > 0:
                    # Delete entire collection (will be recreated during sync if needed)
                    client.delete_collection(collection_name)
                    logger.info(f"Cleared {point_count} Qdrant vectors for task {task_id}")
                    return point_count
                else:
                    # Delete empty collection to ensure clean state
                    client.delete_collection(collection_name)
                    logger.info(f"Removed empty Qdrant collection for task {task_id}")
                    return 0
            else:
                logger.info(f"Qdrant collection {collection_name} does not exist yet")
                return 0

        except Exception as e:
            logger.warning(f"Error clearing Qdrant task data: {e}")
            return 0
    
    async def clear_task_files(self, task_id: UUID, file_paths: List[str]) -> int:
        """
        Delete Qdrant points for specific files within a task's collection.
        Uses the file_path payload index for efficient filtering.
        """
        from qdrant_client.models import Filter, FieldCondition, MatchValue, MatchAny

        client = self._get_client()
        collection_name = self._get_collection_name(task_id)

        try:
            collections = client.get_collections().collections
            if not any(c.name == collection_name for c in collections):
                return 0

            # Delete points matching any of the file paths
            client.delete(
                collection_name=collection_name,
                points_selector=Filter(
                    must=[
                        FieldCondition(
                            key="file_path",
                            match=MatchAny(any=file_paths),
                        ),
                    ]
                ),
            )
            logger.info(f"Deleted Qdrant points for {len(file_paths)} files in task {task_id}")
            return len(file_paths)  # Approximate
        except Exception as e:
            logger.warning(f"Error clearing Qdrant file data: {e}")
            return 0

    async def retag_unchanged_points(
        self,
        old_task_id: UUID,
        new_task_id: UUID,
        changed_file_paths: List[str],
    ) -> int:
        """
        Re-tag unchanged points by:
        1. Renaming old collection to new collection name
        2. Deleting points for changed files from the renamed collection
        3. Updating task_id in payload for remaining points
        """
        from qdrant_client.models import Filter, FieldCondition, MatchValue, MatchAny

        client = self._get_client()
        old_collection = self._get_collection_name(old_task_id)
        new_collection = self._get_collection_name(new_task_id)
        new_task_str = str(new_task_id)

        try:
            collections = client.get_collections().collections
            old_exists = any(c.name == old_collection for c in collections)
            new_exists = any(c.name == new_collection for c in collections)

            if not old_exists:
                logger.warning(f"Old Qdrant collection {old_collection} not found for retag")
                return 0

            # If new collection already exists (crash recovery), delete it
            if new_exists:
                client.delete_collection(new_collection)

            # Step 1: Copy collection by creating new + scrolling + re-uploading
            # Qdrant doesn't support rename, so we update payload in-place on old collection
            # then we'll use it as the new collection.
            # Actually, the simplest approach: update task_id payload on old collection,
            # delete changed files' points, then create an alias or just use collection
            # naming to point to the right one.
            #
            # Since collection name encodes task_id, we need to create a new collection
            # with the new name. Instead, let's just update payload on old collection
            # for the unchanged points, then scroll them into the new collection.
            #
            # Simplest approach: scroll all unchanged points from old collection
            # into new collection, skipping changed files.

            # Get old collection info for vector config
            old_info = client.get_collection(old_collection)
            from qdrant_client.models import Distance, VectorParams, PayloadSchemaType, PointStruct

            # Create new collection
            self._ensure_collection(new_collection)

            # Scroll unchanged points from old collection and re-upload to new
            # Filter: NOT in changed file paths
            offset = None
            total_migrated = 0
            batch_size = 500

            while True:
                scroll_result = client.scroll(
                    collection_name=old_collection,
                    limit=batch_size,
                    offset=offset,
                    with_payload=True,
                    with_vectors=True,
                )
                points, next_offset = scroll_result

                if not points:
                    break

                # Filter out changed files' points
                unchanged_points = []
                for point in points:
                    fp = point.payload.get("file_path", "") if point.payload else ""
                    if fp not in changed_file_paths:
                        # Update task_id in payload
                        new_payload = dict(point.payload) if point.payload else {}
                        new_payload["task_id"] = new_task_str
                        unchanged_points.append(
                            PointStruct(
                                id=point.id,
                                vector=point.vector,
                                payload=new_payload,
                            )
                        )

                if unchanged_points:
                    client.upsert(
                        collection_name=new_collection,
                        points=unchanged_points,
                        wait=True,
                    )
                    total_migrated += len(unchanged_points)

                if next_offset is None:
                    break
                offset = next_offset

            # Delete old collection
            client.delete_collection(old_collection)

            logger.info(
                f"Qdrant retag: migrated {total_migrated} unchanged points "
                f"from {old_collection} to {new_collection}"
            )
            return total_migrated

        except Exception as e:
            logger.error(f"Error during Qdrant retag: {e}")
            return 0

    def close(self):
        """Close the Qdrant client."""
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
