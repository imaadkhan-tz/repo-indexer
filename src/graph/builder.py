"""
Graph construction and management.

This module handles building the knowledge graph with cross-file reference resolution
via the global symbol table.

NOTE: This builder does NOT use in-memory graphs. All data is stored in simple
lists and dictionaries for immediate database persistence.
"""

import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.models import (
    NodeInfo, Edge, ContentNode, VectorNode, Issue,
    AnalysisMetrics, NodeKind
)

logger = logging.getLogger(__name__)


class GraphBuilder:
    """
    Build and manage the code knowledge graph.
    
    The GraphBuilder maintains:
    - Lists of nodes, edges, contents, vectors (NO in-memory graph)
    - A global symbol table for cross-file reference resolution
    - Analysis metrics for tracking progress
    
    The global symbol table is critical for linking references across files.
    When a file imports from another file, the symbol table allows resolving
    the import to the actual definition.
    
    All data is stored in simple collections for immediate database persistence.
    """

    def __init__(self, repo_namespace: Optional[str] = None):
        """
        Initialize graph builder.
        
        Args:
            repo_namespace: Repository identifier for namespacing nodes
        """
        # Simple collections - NO in-memory graph
        self.nodes: Dict[str, NodeInfo] = {}
        self.edges: List[Edge] = []
        self.contents: List[ContentNode] = []
        self.vectors: List[VectorNode] = []
        
        self.metrics = AnalysisMetrics()
        self.repo_namespace = repo_namespace

        # Global symbol table for cross-file reference resolution
        # Maps qualified names (qname) to NodeInfo for all code entities
        self.global_symbol_table: Dict[str, NodeInfo] = {}

        # Issues collected during analysis
        self.issues: List[Issue] = []

        # Global export map for barrel file resolution (JS/TS specific)
        # Maps module paths (e.g., "src/components/index") to their ExportTracker
        self.global_export_map: Dict[str, Any] = {}

        # Thread lock for parallel processing safety
        self._lock = threading.Lock()

    def add_analysis(
        self,
        nodes: Dict[str, NodeInfo],
        edges: List[Edge],
        contents: List[ContentNode],
        vectors: List[VectorNode],
        issues: List[Issue],
    ) -> None:
        """
        Add analysis results to graph collections (thread-safe).
        
        This method:
        1. Adds nodes to collections and global symbol table
        2. Adds content and vector nodes to lists
        3. Adds edges to list
        4. Updates metrics
        
        Args:
            nodes: Dictionary of node_id -> NodeInfo
            edges: List of Edge relationships
            contents: List of ContentNode for code/docs
            vectors: List of VectorNode for embeddings
            issues: List of detected Issue objects
        """
        with self._lock:
            # Add entity nodes
            for info in nodes.values():
                if self.repo_namespace and not info.repo_namespace:
                    info.repo_namespace = self.repo_namespace

                # Store in nodes dict
                self.nodes[info.id] = info

                # Add to global symbol table for cross-file reference resolution
                # Only add real code entities with spans (not CONTENT, VECTOR, or EXTERNAL placeholders)
                # EXTERNAL placeholders should not be in the symbol table
                if info.qname and info.span and info.kind not in [NodeKind.CONTENT, NodeKind.VECTOR, NodeKind.EXTERNAL]:
                    self.global_symbol_table[info.qname] = info
                    logger.debug(f"Added to global symbol table: {info.qname} ({info.kind.value})")

                # Update metrics
                self._update_metrics_for_node(info)

            # Add content nodes
            for content in contents:
                if self.repo_namespace and not content.repo_namespace:
                    content.repo_namespace = self.repo_namespace
                self.contents.append(content)

            # Add vector nodes
            for vector in vectors:
                if self.repo_namespace and not vector.repo_namespace:
                    vector.repo_namespace = self.repo_namespace
                self.vectors.append(vector)

            # Add edges
            for edge in edges:
                self.edges.append(edge)
                
                if edge.edge_type.value == "IMPORTS":
                    self.metrics.total_imports += 1

            # Store issues
            self.issues.extend(issues)
            self.metrics.total_issues += len(issues)

    def _update_metrics_for_node(self, info: NodeInfo) -> None:
        """Update metrics based on node kind."""
        if info.kind == NodeKind.MODULE:
            self.metrics.total_modules += 1
        elif info.kind == NodeKind.CLASS:
            self.metrics.total_classes += 1
        elif info.kind == NodeKind.FUNCTION:
            self.metrics.total_functions += 1
        elif info.kind == NodeKind.METHOD:
            self.metrics.total_methods += 1
        elif info.kind == NodeKind.VARIABLE:
            self.metrics.total_variables += 1
        elif info.kind == NodeKind.FILE:
            self.metrics.total_files += 1
            self.metrics.total_lines += info.metadata.get("lines", 0)
            self.metrics.add_language_file(info.language)

    def get_symbol(self, qname: str) -> Optional[NodeInfo]:
        """
        Retrieve a symbol from the global symbol table by qualified name.
        
        This enables cross-file reference resolution by allowing analyzers
        to look up entities defined in other files.
        
        Args:
            qname: Fully qualified name of the symbol to retrieve
            
        Returns:
            NodeInfo if found, None otherwise
        """
        return self.global_symbol_table.get(qname)

    def get_symbols_by_name(self, name: str) -> List[NodeInfo]:
        """
        Retrieve all symbols with a matching simple name (not qualified).
        
        Useful for fuzzy matching when the full qualified name is unknown.
        
        Args:
            name: Simple name to search for
            
        Returns:
            List of matching NodeInfo objects
        """
        matches = []
        for qname, info in self.global_symbol_table.items():
            if info.name == name or qname.endswith(f".{name}"):
                matches.append(info)
        return matches

    def has_symbol(self, qname: str) -> bool:
        """Check if a symbol exists in the global symbol table."""
        return qname in self.global_symbol_table

    def get_symbol_table_size(self) -> int:
        """Get the number of symbols in the global symbol table."""
        return len(self.global_symbol_table)

    def register_export_tracker(self, module_path: str, export_tracker: Any) -> None:
        """
        Register an export tracker for a module.

        Called after analyzing a JS/TS file to track its exports
        for barrel file resolution.

        Args:
            module_path: Module path (e.g., "src/components/index")
            export_tracker: ExportTracker instance from the analyzer
        """
        with self._lock:
            self.global_export_map[module_path] = export_tracker

    def resolve_barrel_exports(self) -> None:
        """
        Resolve re-exports across the global export map.

        This iteratively resolves barrel file chains:
        - export { Button } from './Button'
        - export * from './forms'

        After resolution, each ExportInfo.node_info points to the
        actual definition node from the global symbol table.
        """
        if not self.global_export_map:
            return

        logger.info(f"Resolving barrel file exports across {len(self.global_export_map)} modules...")

        # Import ExportKind and ExportInfo here to avoid circular imports
        from ..languages.typescript.analyzers.export_tracker import ExportKind, ExportInfo

        # Iteratively resolve re-exports until no changes (handles chained re-exports)
        max_iterations = 10
        for iteration in range(max_iterations):
            changes = 0

            for module_path, tracker in self.global_export_map.items():
                # Resolve `export * from './module'` patterns
                for source_specifier in tracker.reexport_all_sources:
                    # The source_specifier is the raw module specifier from the export statement.
                    # We need to find the matching module in our export map.
                    resolved_source = self._find_module_in_export_map(source_specifier, module_path)
                    if resolved_source and resolved_source in self.global_export_map:
                        source_tracker = self.global_export_map[resolved_source]
                        for name, export_info in source_tracker.exports.items():
                            if name not in tracker.exports and name != 'default':
                                tracker.exports[name] = ExportInfo(
                                    exported_name=name,
                                    local_name=export_info.local_name,
                                    kind=ExportKind.REEXPORT,
                                    source_module=resolved_source,
                                    node_info=export_info.node_info,
                                )
                                changes += 1

                # Resolve named re-exports that don't have node_info yet
                for name, export_info in list(tracker.exports.items()):
                    if export_info.kind == ExportKind.REEXPORT and export_info.source_module and not export_info.node_info:
                        resolved_source = self._find_module_in_export_map(
                            export_info.source_module, module_path
                        )
                        if resolved_source and resolved_source in self.global_export_map:
                            source_tracker = self.global_export_map[resolved_source]
                            source_export = source_tracker.get_export(export_info.local_name)
                            if source_export and source_export.node_info:
                                export_info.node_info = source_export.node_info
                                changes += 1

            if changes == 0:
                break
            logger.debug(f"Barrel resolution iteration {iteration + 1}: {changes} exports resolved")

        # Link exports to actual definitions from the global symbol table
        linked = 0
        for module_path, tracker in self.global_export_map.items():
            for name, export_info in tracker.exports.items():
                if export_info.node_info:
                    continue

                # Try to find the definition in the global symbol table
                local_name = export_info.local_name or name
                # Try qualified name with module path
                qname = f"{module_path}.{local_name}"
                if qname in self.global_symbol_table:
                    export_info.node_info = self.global_symbol_table[qname]
                    linked += 1
                    continue

                # Try searching by simple name in the same module
                for sym_qname, sym_info in self.global_symbol_table.items():
                    if sym_info.name == local_name and sym_qname.startswith(module_path + "."):
                        export_info.node_info = sym_info
                        linked += 1
                        break

        if linked > 0:
            logger.info(f"Linked {linked} exports to their definitions via global symbol table")

        # Count resolved vs unresolved
        total = sum(len(t.exports) for t in self.global_export_map.values())
        resolved = sum(
            1 for t in self.global_export_map.values()
            for e in t.exports.values() if e.node_info
        )
        logger.info(f"Barrel file resolution complete: {resolved}/{total} exports resolved")

    def _find_module_in_export_map(self, specifier: str, context_module: str) -> Optional[str]:
        """
        Find a module in the export map by its specifier relative to a context module.

        Args:
            specifier: The module specifier (e.g., './Button', '../utils')
            context_module: The module path from which the specifier is relative

        Returns:
            Module path in the export map, or None if not found
        """
        if not specifier.startswith('.'):
            # Absolute/package import - check if it's directly in the map
            if specifier in self.global_export_map:
                return specifier
            return None

        # Resolve relative to context module's directory
        import posixpath
        context_dir = posixpath.dirname(context_module)
        resolved = posixpath.normpath(posixpath.join(context_dir, specifier))

        # Try exact match
        if resolved in self.global_export_map:
            return resolved

        # Try with /index suffix (barrel file pattern)
        index_path = posixpath.join(resolved, "index")
        if index_path in self.global_export_map:
            return index_path

        return None

    def resolve_barrel_edges(self) -> None:
        """
        Redirect edges that point to barrel file re-exports to their actual definitions.

        After barrel export resolution, this method walks all edges and redirects
        any that target a barrel file module to the actual definition node.
        """
        if not self.global_export_map:
            return

        edge_redirects: Dict[str, str] = {}

        # Build redirect map from EXTERNAL nodes that can be resolved through exports
        for node_id, node_info in list(self.nodes.items()):
            if node_info.kind != NodeKind.EXTERNAL:
                continue
            if not node_info.qname:
                continue

            # Parse qname: "module/path.exportedName"
            parts = node_info.qname.rsplit('.', 1)
            if len(parts) != 2:
                continue

            module_path, export_name = parts

            # Check if module is in our export map
            tracker = self.global_export_map.get(module_path)
            if not tracker:
                # Try index pattern
                import posixpath
                index_path = posixpath.join(module_path, "index")
                tracker = self.global_export_map.get(index_path)

            if not tracker:
                continue

            # Try to resolve through exports
            export_info = tracker.get_export(export_name)
            if export_info and export_info.node_info and export_info.node_info.id != node_id:
                edge_redirects[node_id] = export_info.node_info.id
                logger.debug(
                    f"Barrel redirect: {node_info.qname} -> "
                    f"{export_info.node_info.qname}"
                )

            # Also try 'default' for default imports
            if export_name == 'default':
                export_info = tracker.get_export('default')
                if export_info and export_info.node_info and export_info.node_info.id != node_id:
                    edge_redirects[node_id] = export_info.node_info.id

        if not edge_redirects:
            return

        # Apply redirects to edges
        updated_edges: List[Edge] = []
        for edge in self.edges:
            new_src = edge_redirects.get(edge.src_id, edge.src_id)
            new_dst = edge_redirects.get(edge.dst_id, edge.dst_id)

            if new_src != edge.src_id or new_dst != edge.dst_id:
                updated_edges.append(
                    Edge(
                        src_id=new_src,
                        dst_id=new_dst,
                        edge_type=edge.edge_type,
                        properties=edge.properties.copy() if edge.properties else {},
                    )
                )
            else:
                updated_edges.append(edge)

        self.edges = updated_edges

        # Remove redirected EXTERNAL nodes
        for old_id in edge_redirects:
            self.nodes.pop(old_id, None)

        logger.info(f"Resolved {len(edge_redirects)} barrel file edge redirects")

    def cleanup_orphaned_placeholders(self) -> None:
        """
        Clean up orphaned placeholder nodes created for cross-file references.
        
        When files are analyzed, they may create placeholder nodes for imported
        symbols before the definition file is analyzed. This function removes
        those placeholders and redirects edges to the actual definition nodes.
        """
        nodes_to_remove: List[str] = []
        edge_redirects: Dict[str, str] = {}

        # Build index by simple name for fuzzy matching
        definitions_by_name: Dict[str, List[NodeInfo]] = {}
        for qname, node_info in self.global_symbol_table.items():
            simple_name = qname.split('.')[-1]
            if simple_name not in definitions_by_name:
                definitions_by_name[simple_name] = []
            definitions_by_name[simple_name].append(node_info)

        # Find orphaned placeholders: nodes with no span that have a real definition,
        # OR EXTERNAL nodes whose qname matches an internal definition
        for node_id, node_info in self.nodes.items():
            if node_info.kind in [
                NodeKind.CONTENT,
                NodeKind.VECTOR,
                NodeKind.REPOSITORY,
                NodeKind.FILE,
            ]:
                continue

            if not node_info.qname:
                continue

            # Only process EXTERNAL nodes or placeholder nodes without spans
            if node_info.kind != NodeKind.EXTERNAL and node_info.span is not None:
                continue

            # Try to find matching internal definition
            real_definition = None
            
            # 1. Try exact qname match
            if node_info.qname in self.global_symbol_table:
                real_definition = self.global_symbol_table[node_info.qname]
            
            # 2. Try matching by simple name
            if not real_definition:
                simple_name = node_info.qname.split('.')[-1]
                candidates = definitions_by_name.get(simple_name, [])
                
                # Filter candidates: must match package path
                # e.g., EXTERNAL "src.db.DbContext" should match "src.db.context.DbContext"
                external_parts = node_info.qname.split('.')
                
                for candidate in candidates:
                    candidate_parts = candidate.qname.split('.')
                    
                    # Check if external qname is a "shortened" version of candidate
                    # All parts of external must appear in order in candidate
                    if len(candidate_parts) >= len(external_parts):
                        # Try to match parts - candidate can have extra parts in the middle (like filename)
                        match = True
                        ext_idx = 0
                        for cand_idx, cand_part in enumerate(candidate_parts):
                            if ext_idx < len(external_parts) and external_parts[ext_idx] == cand_part:
                                ext_idx += 1
                        
                        # All external parts must be matched
                        if ext_idx == len(external_parts):
                            real_definition = candidate
                            break

            if not real_definition:
                continue

            # Skip if this IS the real definition
            if real_definition.id == node_id:
                continue

            # Mark for removal and redirect edges
            nodes_to_remove.append(node_id)
            edge_redirects[node_id] = real_definition.id
            logger.debug(
                f"Marking {node_info.kind.value} placeholder '{node_info.qname}' "
                f"for removal (redirecting to {real_definition.kind.value} '{real_definition.qname}')"
            )

        if not edge_redirects:
            logger.info("No orphaned placeholders found to clean up")
            return

        # Redirect edges from placeholders to real definitions
        updated_edges: List[Edge] = []

        for edge in self.edges:
            new_src = edge.src_id
            new_dst = edge.dst_id
            modified = False

            if new_src in edge_redirects:
                new_src = edge_redirects[new_src]
                modified = True

            if new_dst in edge_redirects:
                new_dst = edge_redirects[new_dst]
                modified = True

            if modified:
                updated_edges.append(
                    Edge(
                        src_id=new_src,
                        dst_id=new_dst,
                        edge_type=edge.edge_type,
                        properties=edge.properties.copy() if edge.properties else {},
                    )
                )
            else:
                updated_edges.append(edge)

        # Replace edges list
        self.edges = updated_edges

        # Remove placeholder nodes
        for node_id in nodes_to_remove:
            self.nodes.pop(node_id, None)

        if nodes_to_remove:
            logger.info(f"Cleaned up {len(nodes_to_remove)} orphaned placeholder/external nodes")

    def export_jsonl(self, nodes_path: Path, edges_path: Path) -> None:
        """Export graph to JSONL format."""
        logger.info(f"Exporting JSONL to {nodes_path.parent}")
        nodes_path.parent.mkdir(parents=True, exist_ok=True)

        # Export nodes
        with open(nodes_path, "w", encoding="utf-8") as f:
            for node_id, node_info in self.nodes.items():
                record = {"id": node_id, **node_info.to_dict()}
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            
            # Export contents
            for content in self.contents:
                record = content.to_dict()
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            
            # Export vectors
            for vector in self.vectors:
                record = vector.to_dict()
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

        # Export edges
        with open(edges_path, "w", encoding="utf-8") as f:
            for edge in self.edges:
                record = edge.to_dict()
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

        logger.info(f"JSONL exported: nodes={nodes_path}, edges={edges_path}")

    def get_statistics(self) -> Dict[str, Any]:
        """Get graph statistics."""
        return {
            "nodes": len(self.nodes) + len(self.contents) + len(self.vectors),
            "edges": len(self.edges),
            "symbols": len(self.global_symbol_table),
            **self.metrics.to_dict(),
        }

    def get_nodes_by_kind(self, kind: NodeKind) -> List[NodeInfo]:
        """Get all nodes of a specific kind."""
        return [
            node for node in self.nodes.values()
            if node.kind == kind
        ]

    def get_edges_by_type(self, edge_type: str) -> List[Edge]:
        """Get all edges of a specific type."""
        return [
            edge for edge in self.edges
            if edge.edge_type.value == edge_type
        ]

    def to_dict(self) -> Dict[str, Any]:
        """Convert graph to dictionary for serialization."""
        all_nodes = []
        all_nodes.extend([{"id": nid, **n.to_dict()} for nid, n in self.nodes.items()])
        all_nodes.extend([c.to_dict() for c in self.contents])
        all_nodes.extend([v.to_dict() for v in self.vectors])
        
        return {
            "nodes": all_nodes,
            "edges": [e.to_dict() for e in self.edges],
            "metrics": self.metrics.to_dict(),
            "issues": [issue.to_dict() for issue in self.issues],
        }