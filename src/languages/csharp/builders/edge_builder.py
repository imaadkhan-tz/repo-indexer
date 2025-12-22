"""
Edge builder utilities for C# analyzer.

Handles creation and management of edges (relationships) in the code graph.
"""

import logging
from typing import List, Dict, Any

from ....core.models import Edge, EdgeType, ContentNode, VectorNode
from ....core.utils import sha1_text
from ...base import BaseEdgeBuilder

logger = logging.getLogger(__name__)


class EdgeBuilder(BaseEdgeBuilder):
    """
    Handles creation and management of edges in the code graph.
    """
    
    def __init__(self, language: str = "csharp"):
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
        logger.debug(f"Edge created: {edge_type.value} from {source_id[:8]}... to {target_id[:8]}...")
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
        """Add content node for an entity."""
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
        """Add vector embedding for content."""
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
        return self.edges
    
    def get_contents(self) -> List[ContentNode]:
        return self.contents
    
    def get_vectors(self) -> List[VectorNode]:
        return self.vectors
    
    def get_edge_statistics(self) -> Dict[str, int]:
        from collections import Counter
        return dict(Counter(e.edge_type.value for e in self.edges))
