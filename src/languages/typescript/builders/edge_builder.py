"""
Edge builder utilities for TypeScript/JavaScript analyzer.

Handles creation and management of edges (relationships) in the code graph.
"""

import logging
from typing import Any, Dict, List

from ....core.models import Edge, EdgeType, ContentNode, VectorNode, NodeKind
from ....core.utils import sha1_text
from ...base import BaseEdgeBuilder

logger = logging.getLogger(__name__)


class EdgeBuilder(BaseEdgeBuilder):
    """
    Handles creation and management of edges in the code graph.

    Creates relationship edges between code entities such as:
    - Imports/exports
    - Function calls
    - Class inheritance
    - Type annotations
    - And more
    """

    def __init__(self, language: str = "typescript"):
        """
        Initialize the edge builder.

        Args:
            language: Programming language name
        """
        BaseEdgeBuilder.__init__(self, language=language)

    def add_edge(
        self,
        source_id: str,
        target_id: str,
        edge_type: EdgeType,
        **props
    ) -> None:
        """
        Add an edge to the graph.

        This implements the abstract method from BaseEdgeBuilder.

        Args:
            source_id: ID of the source node
            target_id: ID of the target node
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
        edge = Edge(
            src_id=source_id,
            dst_id=target_id,
            edge_type=edge_type,
            properties=kwargs
        )
        logger.debug(
            f"Edge created: {edge_type.value} from {source_id[:8]}... to {target_id[:8]}..."
        )
        return edge

    def add_import_edge(
        self,
        source_id: str,
        target_id: str,
        import_kind: str = "named",
        is_type_only: bool = False,
        is_dynamic: bool = False,
        **props
    ) -> None:
        """
        Add an import relationship edge.

        Args:
            source_id: ID of the importing module/file
            target_id: ID of the imported entity
            import_kind: Kind of import (named, default, namespace)
            is_type_only: Whether this is a type-only import
            is_dynamic: Whether this is a dynamic import()
            **props: Additional properties
        """
        self.add_edge(
            source_id,
            target_id,
            EdgeType.IMPORTS,
            import_kind=import_kind,
            type_only=is_type_only,
            dynamic=is_dynamic,
            **props
        )

    def add_export_edge(
        self,
        source_id: str,
        target_id: str,
        export_kind: str = "named",
        is_default: bool = False,
        is_reexport: bool = False,
        **props
    ) -> None:
        """
        Add an export relationship edge.

        Args:
            source_id: ID of the exporting module/file
            target_id: ID of the exported entity
            export_kind: Kind of export (named, default)
            is_default: Whether this is a default export
            is_reexport: Whether this is a re-export
            **props: Additional properties
        """
        self.add_edge(
            source_id,
            target_id,
            EdgeType.EXPORTS,
            export_kind=export_kind,
            default=is_default,
            reexport=is_reexport,
            **props
        )

    def add_call_edge(
        self,
        source_id: str,
        target_id: str,
        is_constructor: bool = False,
        is_async: bool = False,
        **props
    ) -> None:
        """
        Add a function call relationship edge.

        Args:
            source_id: ID of the calling entity
            target_id: ID of the called function/method
            is_constructor: Whether this is a constructor call (new)
            is_async: Whether this is an async call (await)
            **props: Additional properties
        """
        edge_type = EdgeType.INSTANTIATES if is_constructor else EdgeType.CALLS
        self.add_edge(
            source_id,
            target_id,
            edge_type,
            async_call=is_async,
            **props
        )

    def add_inheritance_edge(
        self,
        source_id: str,
        target_id: str,
        is_interface: bool = False,
        **props
    ) -> None:
        """
        Add an inheritance relationship edge.

        Args:
            source_id: ID of the child class/interface
            target_id: ID of the parent class/interface
            is_interface: Whether this is interface implementation
            **props: Additional properties
        """
        edge_type = EdgeType.IMPLEMENTS if is_interface else EdgeType.INHERITS
        self.add_edge(source_id, target_id, edge_type, **props)

    def add_type_annotation_edge(
        self,
        source_id: str,
        target_id: str,
        annotation_kind: str = "type",
        **props
    ) -> None:
        """
        Add a type annotation relationship edge.

        Args:
            source_id: ID of the annotated entity
            target_id: ID of the type
            annotation_kind: Kind of annotation (type, return, parameter)
            **props: Additional properties
        """
        self.add_edge(
            source_id,
            target_id,
            EdgeType.ANNOTATED_WITH,
            annotation_kind=annotation_kind,
            **props
        )

    def add_decorator_edge(
        self,
        source_id: str,
        target_id: str,
        **props
    ) -> None:
        """
        Add a decorator relationship edge.

        Args:
            source_id: ID of the decorated entity
            target_id: ID of the decorator
            **props: Additional properties
        """
        self.add_edge(source_id, target_id, EdgeType.DECORATED_BY, **props)

    def add_member_edge(
        self,
        parent_id: str,
        member_id: str,
        member_kind: str = "member",
        **props
    ) -> None:
        """
        Add a membership relationship edge.

        Args:
            parent_id: ID of the parent entity (class, namespace)
            member_id: ID of the member entity
            member_kind: Kind of member (method, property, field)
            **props: Additional properties
        """
        self.add_edge(
            member_id,
            parent_id,
            EdgeType.MEMBER_OF,
            member_kind=member_kind,
            **props
        )

    def add_uses_edge(
        self,
        source_id: str,
        target_id: str,
        usage_kind: str = "reference",
        **props
    ) -> None:
        """
        Add a usage relationship edge.

        Args:
            source_id: ID of the using entity
            target_id: ID of the used entity
            usage_kind: Kind of usage (reference, jsx, property_access)
            **props: Additional properties
        """
        self.add_edge(
            source_id,
            target_id,
            EdgeType.USES,
            usage_kind=usage_kind,
            **props
        )

    def add_content(
        self,
        owner_id: str,
        owner_kind: NodeKind,
        owner_qname: str,
        file: str,
        code: str = "",
        docstring: str = "",
    ) -> str:
        """
        Add content node for an entity.

        Args:
            owner_id: ID of the owning entity
            owner_kind: Kind of the owning entity
            owner_qname: Qualified name of the owner
            file: File path
            code: Source code
            docstring: Documentation string (JSDoc/TSDoc)

        Returns:
            Content node ID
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
        return content_id

    def add_vector(
        self,
        content_id: str,
        embedding: List[float],
        model_name: str
    ) -> str:
        """
        Add vector embedding for content.

        Args:
            content_id: ID of the content node
            embedding: Embedding vector
            model_name: Name of the embedding model

        Returns:
            Vector node ID
        """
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
        return vector_id

    def get_edges(self) -> List[Edge]:
        """Get all edges created by this builder."""
        return self.edges

    def get_contents(self) -> List[ContentNode]:
        """Get all content nodes (code + documentation)."""
        return self.contents

    def get_vectors(self) -> List[VectorNode]:
        """Get all vector nodes (embeddings)."""
        return self.vectors

    def get_edge_statistics(self) -> Dict[str, int]:
        """
        Get statistics about edge types.

        Returns:
            Dictionary mapping edge type to count
        """
        from collections import Counter
        return dict(Counter(e.edge_type.value for e in self.edges))
