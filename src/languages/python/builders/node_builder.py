"""
Node builder utilities for Python AST analyzer.

Handles creation and management of nodes in the code graph.
"""

import ast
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
    
    This class provides utilities for:
    - Creating stable node IDs
    - Extracting spans (location) from AST nodes
    - Extracting source code slices
    - Managing node creation and deduplication
    - Maintaining symbol tables for quick lookups
    """
    
    def __init__(
        self,
        file_path: Path,
        source: str,
        repo_root: Path,
        language: str = "python",
        global_symbol_table: Optional[Dict[str, NodeInfo]] = None
    ):
        """
        Initialize the node builder.
        
        Args:
            file_path: Path to the file being analyzed
            source: Source code content
            repo_root: Repository root directory
            language: Programming language name
            global_symbol_table: Optional reference to global symbol table from GraphBuilder
        """
        # Initialize BaseNodeBuilder with repo_root for relative path computation
        BaseNodeBuilder.__init__(self, file_path, repo_root=repo_root)
        
        self.source = source
        self.repo_root = repo_root
        self.language = language
        
        # Symbol table for quick qname lookups (except EXTERNAL nodes)
        # This is the local symbol table for this file
        self.symbol_table: Dict[str, NodeInfo] = {}
        
        # Reference to global symbol table (shared across all files)
        # Used for cross-file reference resolution
        self.global_symbol_table = global_symbol_table or {}
    
    def span_for(self, node: Optional[ast.AST]) -> Optional[Span]:
        """
        Extract span (location) from AST node.
        
        Args:
            node: AST node to extract location from
            
        Returns:
            Span object with line and column information
        """
        if not node or not hasattr(node, "lineno"):
            return None
        return Span(
            start_line=getattr(node, "lineno", 1),
            start_col=getattr(node, "col_offset", 0),
            end_line=getattr(node, "end_lineno", getattr(node, "lineno", 1)),
            end_col=getattr(node, "end_col_offset", getattr(node, "col_offset", 0)),
        )
    
    def slice_text(self, node: Optional[ast.AST]) -> str:
        """
        Extract source code for AST node.
        
        Args:
            node: AST node to extract source code from
            
        Returns:
            Source code as string
        """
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
    
    def stable_id(self, kind: NodeKind, qname: str, node: Optional[ast.AST]) -> str:
        """
        Generate stable ID for node.
        
        Args:
            kind: Type of node
            qname: Qualified name
            node: AST node
            
        Returns:
            Stable hash-based identifier
        """
        span = self.span_for(node)
        slice_hash = sha1_text(self.slice_text(node)) if node else ""
        base = f"{self.relative_file_path.as_posix()}|{kind.value}|{qname}|{span}|{slice_hash}"
        return sha1_text(base)

    def mk_node(
        self,
        kind: NodeKind,
        qname: str,
        name: str,
        node: Optional[ast.AST],
        **metadata
    ) -> NodeInfo:
        """
        Create a NodeInfo object.

        Args:
            kind: Type of node
            qname: Fully qualified name
            name: Simple name
            node: AST node (can be None)
            **metadata: Additional metadata

        Returns:
            NodeInfo object
        """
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
        """
        Add node to graph if not exists.
        
        Args:
            info: NodeInfo to add
            
        Returns:
            The NodeInfo from the graph (existing or newly added)
        """
        if info.id not in self.nodes:
            self.nodes[info.id] = info
            # Add to symbol table for quick qname lookups (except EXTERNAL nodes)
            if info.kind != NodeKind.EXTERNAL:
                self.symbol_table[info.qname] = info
        return self.nodes[info.id]
    
    def external_node(self, qname: str) -> NodeInfo:
        """
        Create or get an external node.
        
        External nodes represent entities defined outside the current file
        (e.g., imported modules, standard library functions). Filters out
        common Python built-ins that don't need explicit nodes.
        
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

        # Common built-in types and functions that we don't want to create nodes for
        python_builtins = {
            'None', 'True', 'False', 'Ellipsis', 'NotImplemented',
            'bool', 'int', 'float', 'complex', 'str', 'bytes', 'bytearray',
            'list', 'tuple', 'dict', 'set', 'frozenset', 'range',
            'object', 'type', 'super', 'property', 'staticmethod', 'classmethod',
            'len', 'abs', 'all', 'any', 'ascii', 'bin', 'callable', 'chr',
            'compile', 'delattr', 'dir', 'divmod', 'enumerate', 'eval',
            'exec', 'filter', 'format', 'getattr', 'globals', 'hasattr',
            'hash', 'hex', 'id', 'input', 'isinstance', 'issubclass',
            'iter', 'locals', 'map', 'max', 'min', 'next', 'oct',
            'open', 'ord', 'pow', 'print', 'repr', 'reversed', 'round',
            'setattr', 'slice', 'sorted', 'sum', 'vars', 'zip',
            'Exception', 'BaseException', 'KeyboardInterrupt', 'SystemExit',
            'StopIteration', 'GeneratorExit', 'ArithmeticError', 'AssertionError',
            'AttributeError', 'BufferError', 'EOFError', 'ImportError',
            'LookupError', 'MemoryError', 'NameError', 'OSError',
            'ReferenceError', 'RuntimeError', 'SyntaxError', 'SystemError',
            'TypeError', 'ValueError', 'Warning', 'DeprecationWarning',
            'PendingDeprecationWarning', 'RuntimeWarning', 'SyntaxWarning',
            'UserWarning', 'FutureWarning', 'ImportWarning', 'UnicodeWarning',
            'BytesWarning', 'ResourceWarning', 'ConnectionError',
            'BlockingIOError', 'ChildProcessError', 'FileExistsError',
            'FileNotFoundError', 'InterruptedError', 'IsADirectoryError',
            'NotADirectoryError', 'PermissionError', 'ProcessLookupError',
            'TimeoutError', 'IndexError', 'KeyError', 'UnboundLocalError',
            'UnicodeError', 'UnicodeEncodeError', 'UnicodeDecodeError',
            'UnicodeTranslateError', 'RecursionError', 'FloatingPointError',
            'OverflowError', 'ZeroDivisionError', 'ModuleNotFoundError',
            'NotImplementedError', 'IndentationError', 'TabError'
        }
        
        # Extract the base name (last component) for built-in check
        base_name = qname.split('.')[-1]
        
        # Skip creating external nodes for pure built-ins
        # But allow them if they're part of a module path (e.g., 'os.path' is OK)
        if '.' not in qname and base_name in python_builtins:
            # Create a minimal placeholder that won't pollute the graph
            qname = f"builtins.{base_name}"
        
        info = self.mk_node(NodeKind.EXTERNAL, qname=qname, name=qname.split(".")[-1], node=None)
        return self.ensure_node(info)
    
    def get_nodes(self) -> Dict[str, NodeInfo]:
        """Get all created nodes."""
        return self.nodes
    
    def get_symbol_table(self) -> Dict[str, NodeInfo]:
        """Get the symbol table."""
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
