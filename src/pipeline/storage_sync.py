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
            try:
                from neo4j import GraphDatabase
                self._driver = GraphDatabase.driver(
                    settings.neo4j_uri,
                    auth=(settings.neo4j_user, settings.neo4j_password)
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
            result = await session.execute(count_query)
            total_nodes = len(list(result.scalars().all()))
        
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
                    
                    result = await session.execute(query)
                    nodes = list(result.scalars().all())
                    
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
        loop = asyncio.get_event_loop()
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
                    
                    # Add optional properties - store full content for agent access
                    if node.docstring:
                        props["docstring"] = node.docstring

                    if node.code_snippet:
                        props["code_snippet"] = node.code_snippet

                    if node.embedding_text:
                        props["embedding_text"] = node.embedding_text

                    if node.properties:
                        for key, value in node.properties.items():
                            if isinstance(value, (str, int, float, bool)):
                                props[key] = value
                    
                    nodes_data.append(props)
                
                # Use UNWIND for bulk insert - much faster than individual queries
                # Try simple UNWIND approach first (works without APOC)
                try:
                    # Group by node type for efficient MERGE
                    nodes_by_type = {}
                    for node_data in nodes_data:
                        node_type = node_data['node_type']
                        if node_type not in nodes_by_type:
                            nodes_by_type[node_type] = []
                        nodes_by_type[node_type].append(node_data)
                    
                    # Process each node type separately
                    for node_type, type_nodes in nodes_by_type.items():
                        query = f"""
                            UNWIND $nodes AS nodeData
                            MERGE (n:{node_type} {{id: nodeData.id, task_id: nodeData.task_id}})
                            SET n += nodeData, n:Node
                            RETURN count(n) as created
                        """
                        session.run(query, nodes=type_nodes)  # type: ignore

                except Exception as e:
                    logger.warning(f"Bulk UNWIND failed, using individual inserts: {e}")
                    # Fallback to individual inserts if UNWIND fails
                    for node_data in nodes_data:
                        node_type = node_data.pop('node_type')
                        fallback_query = f"""
                            MERGE (n:{node_type} {{id: $id, task_id: $task_id}})
                            SET n += $props, n:Node
                            RETURN n
                        """
                        session.run(fallback_query, id=node_data['id'], task_id=task_id_str, props=node_data)  # type: ignore
        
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
            result = await session.execute(count_query)
            total_edges = len(list(result.scalars().all()))
        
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
                    
                    result = await session.execute(query)
                    edges = list(result.scalars().all())
                    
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
        loop = asyncio.get_event_loop()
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

                # Create edges in bulk per type — scoped to current task's nodes
                # Use :Node label so Neo4j can leverage the task_id index
                for edge_type, edge_list in edges_by_type.items():
                    query = f"""
                        UNWIND $edges AS edgeData
                        MATCH (a:Node {{id: edgeData.source_id, task_id: $task_id}})
                        MATCH (b:Node {{id: edgeData.target_id, task_id: $task_id}})
                        MERGE (a)-[r:{edge_type}]->(b)
                        SET r += edgeData.props
                    """

                    # Process in chunks of 1000 to avoid memory issues
                    chunk_size = 1000
                    for i in range(0, len(edge_list), chunk_size):
                        chunk = edge_list[i:i + chunk_size]
                        session.run(query, edges=chunk, task_id=task_id_str)  # type: ignore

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
        loop = asyncio.get_event_loop()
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
            result = await session.execute(count_query)
            total_vectors = len(list(result.scalars().all()))
        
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
                    
                    result = await session.execute(query)
                    nodes = list(result.scalars().all())
                    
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

        loop = asyncio.get_event_loop()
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

                # Add full content for agent access (no truncation)
                if node.embedding_text:
                    metadata["text"] = node.embedding_text

                if node.code_snippet:
                    metadata["code_snippet"] = node.code_snippet

                if node.docstring:
                    metadata["docstring"] = node.docstring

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
                    wait=False  # Don't wait for indexing, improves throughput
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
    
    def close(self):
        """Close the Qdrant client."""
        if self._client:
            self._client = None
