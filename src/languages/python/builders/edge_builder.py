"""
Edge builder utilities for Python AST analyzer.

Handles creation and management of edges (relationships) in the code graph.
"""

import logging
from typing import Any, Dict, List

from ....core.models import Edge, EdgeType, ContentNode, VectorNode
from ....core.utils import sha1_text
from ...base import BaseEdgeBuilder


logger = logging.getLogger(__name__)


class EdgeBuilder(BaseEdgeBuilder):
    """
    Handles creation and management of edges in the code graph.
    
    This class provides utilities for:
    - Creating typed relationships between nodes
    - Managing edge collections
    - Creating content nodes for entities
    - Tracking relationship metadata
    """
    
    def __init__(self, language: str = "python"):
        """
        Initialize the edge builder.
        
        Args:
            language: Programming language name
        """
        # Initialize BaseEdgeBuilder with language
        BaseEdgeBuilder.__init__(self, language=language)
    
    def add_edge(self, source_id: str, target_id: str, edge_type: EdgeType, **props):
        """
        Add an edge to the graph.
        
        This implements the abstract method from BaseEdgeBuilder.
        
        Args:
            source_id: Source node ID
            target_id: Destination node ID
            edge_type: Type of relationship
            **props: Additional edge properties
        """
        edge = self.create_edge(source_id, target_id, edge_type, **props)
        self.edges.append(edge)
    
    def create_edge(
        self,
        source_id: str,
        target_id: str,
        edge_type: Any,
        **kwargs
    ) -> Edge:
        """
        Create a relationship edge between two nodes.
        
        This implements the abstract method from BaseEdgeBuilder.
        
        Args:
            source_id: ID of the source node
            target_id: ID of the target node
            edge_type: Type of relationship (EdgeType enum value)
            **kwargs: Additional edge metadata
        
        Returns:
            Created Edge object
        """
        edge = Edge(src_id=source_id, dst_id=target_id, edge_type=edge_type, properties=kwargs)
        
        # Log edge creation at debug level
        logger.debug(
            f"Edge created: {edge_type.value} from {source_id[:8]}... to {target_id[:8]}... "
            f"(props: {kwargs if kwargs else 'none'})"
        )
        
        return edge
    
    def add_content(
        self,
        owner_id: str,
        owner_kind,
        owner_qname: str,
        file: str,
        code: str = "",
        docstring: str = "",
    ):
        """
        Add content node for an entity.
        
        Content nodes store the actual source code and documentation
        for code entities, which can be used for embeddings and search.
        
        Args:
            owner_id: The node ID that owns this content
            owner_kind: The kind of the owner node
            owner_qname: The qualified name of the owner
            file: The file path
            code: Source code
            docstring: Documentation string
        """
        text_for_embedding = (docstring or "") + "\n" + (code or "")
        content_id = sha1_text(f"{owner_id}|CONTENT|{sha1_text(text_for_embedding)}")

        content = ContentNode(
            id=content_id,
            owner_id=owner_id,
            owner_kind=owner_kind,
            owner_qname=owner_qname,
            file=file,
            code=code or "",
            docstring=docstring or "",
            text_for_embedding=text_for_embedding.strip(),
            language=self.language,
        )
        self.contents.append(content)
        self.add_edge(owner_id, content_id, EdgeType.HAS_CONTENT)
    
    def add_vector(
        self,
        content_id: str,
        embedding: List[float],
        model_name: str
    ):
        """
        Add vector embedding for content.
        
        Args:
            content_id: Content node ID
            embedding: Vector embedding
            model_name: Name of the embedding model
        """
        from ....core.models import NodeKind
        
        vector_id = sha1_text(f"{content_id}|VECTOR|{model_name}|{len(embedding)}")
        vector = VectorNode(
            id=vector_id,
            owner_id=content_id,
            node_kind=NodeKind.VECTOR,
            dim=int(len(embedding)),
            model_name=model_name,
            embedding=embedding,
        )
        self.vectors.append(vector)
        self.add_edge(content_id, vector_id, EdgeType.INDEXES)
    
    def get_edges(self) -> List[Edge]:
        """Get all created edges."""
        return self.edges
    
    def get_contents(self) -> List[ContentNode]:
        """Get all content nodes."""
        return self.contents
    
    def get_vectors(self) -> List[VectorNode]:
        """Get all vector nodes."""
        return self.vectors
    
    def get_edge_statistics(self) -> Dict[str, int]:
        """
        Get statistics about created edges.
        
        Returns:
            Dictionary mapping edge types to counts
        """
        from collections import Counter
        return dict(Counter(e.edge_type.value for e in self.edges))
