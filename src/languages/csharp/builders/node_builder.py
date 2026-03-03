"""
Node builder utilities for C# analyzer.

Handles creation and management of nodes in the code graph using Tree-sitter.
"""

import logging
from pathlib import Path
from typing import Dict, Optional, Any

from ....core.models import NodeInfo, NodeKind, Span
from ....core.utils import sha1_text
from ...base import BaseNodeBuilder

logger = logging.getLogger(__name__)


class NodeBuilder(BaseNodeBuilder):
    """
    Handles creation and management of nodes in the code graph.
    
    Adapted for C# and Tree-sitter.
    """
    
    def __init__(
        self,
        file_path: Path,
        source: str,
        repo_root: Path,
        language: str = "csharp",
        global_symbol_table: Optional[Dict[str, NodeInfo]] = None
    ):
        # Initialize BaseNodeBuilder with repo_root for relative path computation
        BaseNodeBuilder.__init__(self, file_path, repo_root=repo_root)
        
        self.source = source
        self.repo_root = repo_root
        self.language = language
        
        # Local symbol table for this file
        self.symbol_table: Dict[str, NodeInfo] = {}
        
        # Reference to global symbol table (shared across all files)
        # Used for cross-file reference resolution
        self.global_symbol_table = global_symbol_table or {}
    
    def span_for(self, node: Any) -> Optional[Span]:
        """
        Extract span (location) from Tree-sitter node.
        
        Args:
            node: Tree-sitter node
            
        Returns:
            Span object
        """
        if not node:
            return None
            
        # Tree-sitter uses 0-indexed lines, we use 1-indexed
        return Span(
            start_line=node.start_point[0] + 1,
            start_col=node.start_point[1],
            end_line=node.end_point[0] + 1,
            end_col=node.end_point[1],
        )
    
    def slice_text(self, node: Any) -> str:
        """
        Extract source code for Tree-sitter node.
        """
        if not node:
            return ""
        
        # Tree-sitter nodes usually have a 'text' attribute (bytes)
        if hasattr(node, 'text') and node.text:
            return node.text.decode('utf-8')
            
        # Fallback to slicing source manually if needed
        span = self.span_for(node)
        if not span:
            return ""

        lines = self.source.splitlines(keepends=True)
        start = max(0, span.start_line - 1)
        end = max(0, span.end_line - 1)

        if start >= len(lines) or end >= len(lines):
            return ""

        if start == end:
            line = lines[start]
            return line[span.start_col:span.end_col]

        first = lines[start][span.start_col:]
        middle = "".join(lines[start + 1:end])
        last = lines[end][:span.end_col]
        return first + middle + last
    
    def stable_id(self, kind: NodeKind, qname: str, node: Any) -> str:
        """Generate stable ID for node."""
        span = self.span_for(node)
        slice_hash = sha1_text(self.slice_text(node)) if node else ""
        base = f"{self.relative_file_path.as_posix()}|{kind.value}|{qname}|{span}|{slice_hash}"
        return sha1_text(base)

    def mk_node(
        self,
        kind: NodeKind,
        qname: str,
        name: str,
        node: Any,
        **metadata
    ) -> NodeInfo:
        """Create a NodeInfo object."""
        span = self.span_for(node)
        slice_hash = sha1_text(self.slice_text(node)) if node else ""
        node_id = self.stable_id(kind, qname, node)

        return NodeInfo(
            id=node_id,
            kind=kind,
            qname=qname,
            name=name,
            file=str(self.relative_file_path),
            language=self.language,
            span=span,
            hash=slice_hash,
            metadata=metadata,
        )
    
    def ensure_node(self, info: NodeInfo) -> NodeInfo:
        """Add node to graph if not exists."""
        if info.id not in self.nodes:
            self.nodes[info.id] = info
            if info.kind != NodeKind.EXTERNAL:
                self.symbol_table[info.qname] = info
        return self.nodes[info.id]
    
    def external_node(self, qname: str) -> NodeInfo:
        """
        Create or get an external node.
        
        External nodes represent entities defined outside the current file.
        During Pass 1, this creates EXTERNAL nodes that will be cleaned up
        later if they match internal definitions in the global symbol table.
        
        Args:
            qname: Fully qualified name of external entity
            
        Returns:
            NodeInfo for the external entity
        """
        # Check local symbol table first (same-file references)
        if qname in self.symbol_table:
            return self.symbol_table[qname]
        
        # Check global symbol table (cross-file references from Pass 1)
        if self.global_symbol_table and qname in self.global_symbol_table:
            return self.global_symbol_table[qname]
        
        # C# built-ins (simplified list)
        csharp_builtins = {
            'int', 'string', 'bool', 'double', 'float', 'decimal', 'char', 'byte',
            'object', 'void', 'var', 'dynamic', 'List', 'Dictionary', 'Task',
            'Console', 'System', 'Exception'
        }
        
        base_name = qname.split('.')[-1]
        
        if '.' not in qname and base_name in csharp_builtins:
            qname = f"System.{base_name}"
        
        info = self.mk_node(NodeKind.EXTERNAL, qname=qname, name=qname.split(".")[-1], node=None)
        return self.ensure_node(info)
    
    def get_nodes(self) -> Dict[str, NodeInfo]:
        return self.nodes
    
    def get_symbol_table(self) -> Dict[str, NodeInfo]:
        return self.symbol_table
    
    # Implement abstract methods from BaseNodeBuilder
    def create_node(
        self,
        kind: Any,
        name: str,
        qualified_name: str,
        **kwargs
    ) -> NodeInfo:
        """
        Create a new code entity node.
        
        This implements the abstract method from BaseNodeBuilder.
        
        Args:
            kind: Type of the node (NodeKind enum value)
            name: Simple name of the entity
            qualified_name: Fully qualified name
            **kwargs: Additional language-specific attributes
        
        Returns:
            Created NodeInfo object
        """
        node = kwargs.get('node')
        return self.mk_node(kind, qualified_name, name, node, **kwargs)
    
    def generate_node_id(self, qualified_name: str, kind: Any) -> str:
        """
        Generate a unique ID for a node.
        
        This implements the abstract method from BaseNodeBuilder.
        
        Args:
            qualified_name: Fully qualified name of the entity
            kind: Type of the node
        
        Returns:
            Unique node identifier
        """
        return self.stable_id(kind, qualified_name, None)
