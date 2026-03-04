"""
Node builder utilities for Java analyzer.

Handles creation and management of nodes in the code graph using Tree-sitter.
"""

import logging
from pathlib import Path
from typing import Dict, Optional, Any

from ....core.models import NodeInfo, NodeKind, Span
from ....core.utils import sha1_text
from ...base import BaseNodeBuilder
from ..utils.java_lang_types import JAVA_LANG_TYPES as JAVA_BUILTINS, JAVA_PRIMITIVES

logger = logging.getLogger(__name__)


class NodeBuilder(BaseNodeBuilder):
    """
    Handles creation and management of nodes in the code graph.

    Adapted for Java and Tree-sitter.
    """

    def __init__(
        self,
        file_path: Path,
        source: str,
        repo_root: Path,
        language: str = "java",
        global_symbol_table: Optional[Dict[str, NodeInfo]] = None
    ):
        BaseNodeBuilder.__init__(self, file_path, repo_root=repo_root)

        self.source = source
        self.repo_root = repo_root
        self.language = language

        # Local symbol table for this file
        self.symbol_table: Dict[str, NodeInfo] = {}

        # Reference to global symbol table (shared across all files)
        self.global_symbol_table = global_symbol_table or {}

    def span_for(self, node: Any) -> Optional[Span]:
        """
        Extract span (location) from Tree-sitter node.

        Args:
            node: Tree-sitter node

        Returns:
            Span object or None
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
        """Extract source code for Tree-sitter node."""
        if not node:
            return ""

        if hasattr(node, 'text') and node.text:
            return node.text.decode('utf-8')

        # Fallback to slicing source manually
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
            if info.qname and info.kind != NodeKind.EXTERNAL:
                self.symbol_table[info.qname] = info
        return self.nodes[info.id]

    def external_node(self, qname: str) -> NodeInfo:
        """
        Create or get an external node.

        External nodes represent entities defined outside the current file.
        Checks local symbol table, global symbol table, and recognizes
        Java built-in types before creating an EXTERNAL placeholder.

        Args:
            qname: Fully qualified name of external entity

        Returns:
            NodeInfo for the external entity
        """
        # Check local symbol table first (same-file references)
        if qname in self.symbol_table:
            return self.symbol_table[qname]

        # Check global symbol table (cross-file references)
        if self.global_symbol_table and qname in self.global_symbol_table:
            return self.global_symbol_table[qname]

        # Recognize Java built-in types and prefix with java.lang
        base_name = qname.split('.')[-1]
        if '.' not in qname and base_name in JAVA_BUILTINS:
            qname = f"java.lang.{base_name}"

        # Primitives stay as-is (no package prefix)
        # They'll just be EXTERNAL nodes with simple names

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

        Implements the abstract method from BaseNodeBuilder.
        """
        node = kwargs.get('node')
        return self.mk_node(kind, qualified_name, name, node, **kwargs)

    def generate_node_id(self, qualified_name: str, kind: Any) -> str:
        """
        Generate a unique ID for a node.

        Implements the abstract method from BaseNodeBuilder.
        """
        return self.stable_id(kind, qualified_name, None)
