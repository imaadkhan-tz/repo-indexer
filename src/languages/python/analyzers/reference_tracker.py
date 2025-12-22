"""
Reference tracking utilities for Python code analysis.

This module provides utilities for tracking and analyzing references,
usages, and dependencies in Python code.
"""

from collections import defaultdict
from typing import Dict, List, Tuple
from ....core.models import Edge, NodeInfo, EdgeType
from ...base import BaseReferenceTracker


class ReferenceTracker(BaseReferenceTracker):
    """
    Track references and usages across the codebase.

    This class analyzes edges to build comprehensive reference maps
    that show how code entities are used throughout the codebase.
    """

    def __init__(self):
        """Initialize the reference tracker."""
        super().__init__()  # Initialize BaseReferenceTracker
        self.references_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.referenced_by: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.calls_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.called_by: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.instantiates_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.instantiated_by: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.instance_of_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.instances: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)  # class_id -> [(var_id, edge)]
        self.uses_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.used_by: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.imports_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.imported_by: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.raises_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.raised_by: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.defines_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.defined_by: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.parameters_to: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)
        self.parameters_of: Dict[str, List[Tuple[str, Edge]]] = defaultdict(list)

    def add_edges(self, edges: List[Edge], nodes: Dict[str, NodeInfo]):
        """
        Process edges to build reference maps.

        Args:
            edges: List of edges to process
            nodes: Dictionary of nodes by ID
        """
        for edge in edges:
            src_id = edge.src_id
            dst_id = edge.dst_id

            # Track CALLS relationships
            if edge.edge_type == EdgeType.CALLS:
                self.calls_to[src_id].append((dst_id, edge))
                self.called_by[dst_id].append((src_id, edge))

            # Track INSTANTIATES relationships (class constructor calls)
            elif edge.edge_type == EdgeType.INSTANTIATES:
                self.instantiates_to[src_id].append((dst_id, edge))
                self.instantiated_by[dst_id].append((src_id, edge))

            # Track INSTANCE_OF relationships (variable holds class instance)
            elif edge.edge_type == EdgeType.INSTANCE_OF:
                self.instance_of_to[src_id].append((dst_id, edge))
                self.instances[dst_id].append((src_id, edge))

            # Track USES relationships
            elif edge.edge_type == EdgeType.USES:
                self.uses_to[src_id].append((dst_id, edge))
                self.used_by[dst_id].append((src_id, edge))

            # Track REFERENCES relationships
            elif edge.edge_type == EdgeType.REFERENCES:
                self.references_to[src_id].append((dst_id, edge))
                self.referenced_by[dst_id].append((src_id, edge))

            # Track IMPORTS relationships
            elif edge.edge_type == EdgeType.IMPORTS:
                self.imports_to[src_id].append((dst_id, edge))
                self.imported_by[dst_id].append((src_id, edge))

            # Track RAISES relationships
            elif edge.edge_type == EdgeType.RAISES:
                self.raises_to[src_id].append((dst_id, edge))
                self.raised_by[dst_id].append((src_id, edge))

            # Track DEFINES relationships
            elif edge.edge_type == EdgeType.DEFINES:
                self.defines_to[src_id].append((dst_id, edge))
                self.defined_by[dst_id].append((src_id, edge))

            # Track PARAMETER relationships
            elif edge.edge_type == EdgeType.PARAMETER:
                self.parameters_to[src_id].append((dst_id, edge))
                self.parameters_of[dst_id].append((src_id, edge))

    def get_incoming_references(self, node_id: str) -> List[Tuple[str, Edge]]:
        """
        Get all incoming references to a node.

        Args:
            node_id: ID of the node to query

        Returns:
            List of (source_node_id, edge) tuples
        """
        return (
            self.called_by.get(node_id, []) +
            self.instantiated_by.get(node_id, []) +
            self.instances.get(node_id, []) +  # Variables that hold instances of this class
            self.used_by.get(node_id, []) +
            self.referenced_by.get(node_id, []) +
            self.imported_by.get(node_id, []) +
            self.raised_by.get(node_id, []) +
            self.defined_by.get(node_id, []) +
            self.parameters_of.get(node_id, [])
        )

    def get_outgoing_references(self, node_id: str) -> List[Tuple[str, Edge]]:
        """
        Get all outgoing references from a node.

        Args:
            node_id: ID of the node to query

        Returns:
            List of (target_node_id, edge) tuples
        """
        return (
            self.calls_to.get(node_id, []) +
            self.instantiates_to.get(node_id, []) +
            self.instance_of_to.get(node_id, []) +  # Class this variable is an instance of
            self.uses_to.get(node_id, []) +
            self.references_to.get(node_id, []) +
            self.imports_to.get(node_id, []) +
            self.raises_to.get(node_id, []) +
            self.defines_to.get(node_id, []) +
            self.parameters_to.get(node_id, [])
        )

    def get_usage_count(self, node_id: str) -> int:
        """
        Get total number of times a node is referenced/used.

        Args:
            node_id: ID of the node to query

        Returns:
            Total usage count
        """
        return len(self.get_incoming_references(node_id))

    def get_dependency_count(self, node_id: str) -> int:
        """
        Get total number of dependencies from a node.

        Args:
            node_id: ID of the node to query

        Returns:
            Total dependency count
        """
        return len(self.get_outgoing_references(node_id))

    def get_most_used_nodes(self, nodes: Dict[str, NodeInfo], limit: int = 10) -> List[Tuple[NodeInfo, int]]:
        """
        Get the most frequently referenced/used nodes.

        Args:
            nodes: Dictionary of nodes by ID
            limit: Maximum number of nodes to return

        Returns:
            List of (node, usage_count) tuples, sorted by usage count descending
        """
        usage_counts = []
        for node_id, node in nodes.items():
            count = self.get_usage_count(node_id)
            if count > 0:
                usage_counts.append((node, count))

        usage_counts.sort(key=lambda x: x[1], reverse=True)
        return usage_counts[:limit]

    def get_unused_nodes(self, nodes: Dict[str, NodeInfo]) -> List[NodeInfo]:
        """
        Get nodes that are never referenced or used.

        Args:
            nodes: Dictionary of nodes by ID

        Returns:
            List of unused nodes
        """
        unused = []
        for node_id, node in nodes.items():
            # Skip EXTERNAL, FILE, CONTENT, VECTOR nodes
            if node.kind.value in {'EXTERNAL', 'FILE', 'CONTENT', 'VECTOR', 'REPOSITORY', 'MODULE'}:
                continue

            if self.get_usage_count(node_id) == 0:
                unused.append(node)

        return unused

    def get_reference_statistics(self, nodes: Dict[str, NodeInfo]) -> Dict[str, int]:
        """
        Get statistics about references in the codebase.

        Args:
            nodes: Dictionary of nodes by ID

        Returns:
            Dictionary of statistics
        """
        stats = {
            'total_calls': sum(len(edges) for edges in self.calls_to.values()),
            'total_instantiates': sum(len(edges) for edges in self.instantiates_to.values()),
            'total_uses': sum(len(edges) for edges in self.uses_to.values()),
            'total_references': sum(len(edges) for edges in self.references_to.values()),
            'total_imports': sum(len(edges) for edges in self.imports_to.values()),
            'total_raises': sum(len(edges) for edges in self.raises_to.values()),
            'total_defines': sum(len(edges) for edges in self.defines_to.values()),
            'total_parameters': sum(len(edges) for edges in self.parameters_to.values()),
            'nodes_with_incoming_refs': len([
                nid for nid in nodes.keys()
                if self.get_usage_count(nid) > 0
            ]),
            'nodes_with_outgoing_refs': len([
                nid for nid in nodes.keys()
                if self.get_dependency_count(nid) > 0
            ]),
        }

        return stats

    # BaseReferenceTracker abstract method implementations
    def record_reference(self, qualified_name: str) -> None:
        """
        Record a reference to an entity.
        
        Args:
            qualified_name: Fully qualified name of the referenced entity
        """
        if qualified_name not in self.references:
            self.references[qualified_name] = 0
        self.references[qualified_name] += 1

    def get_reference_count(self, qualified_name: str) -> int:
        """
        Get the number of references to an entity.
        
        Args:
            qualified_name: Fully qualified name of the entity
        
        Returns:
            Number of references
        """
        return self.references.get(qualified_name, 0)

    def get_top_references(self, limit: int = 10) -> List[Tuple[str, int]]:
        """
        Get the most referenced entities.
        
        Args:
            limit: Maximum number of results to return
        
        Returns:
            List of (qualified_name, count) tuples
        """
        sorted_refs = sorted(self.references.items(), key=lambda x: x[1], reverse=True)
        return sorted_refs[:limit]

