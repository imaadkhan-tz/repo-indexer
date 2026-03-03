"""
Node builder utilities for TypeScript/JavaScript analyzer.

Handles creation and management of nodes in the code graph using Tree-sitter.
"""

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Set

from ....core.models import NodeInfo, NodeKind, Span
from ....core.utils import sha1_text
from ...base import BaseNodeBuilder

logger = logging.getLogger(__name__)


# JavaScript built-in globals and types
JS_BUILTINS: Set[str] = {
    # Primitives and wrappers
    'Object', 'Array', 'String', 'Number', 'Boolean', 'Symbol', 'BigInt',
    'Function', 'Promise', 'Date', 'RegExp', 'Error', 'Map', 'Set',
    'WeakMap', 'WeakSet', 'Proxy', 'Reflect',

    # Global objects
    'console', 'JSON', 'Math', 'Intl',

    # Global values
    'undefined', 'null', 'NaN', 'Infinity', 'globalThis',

    # Global functions
    'parseInt', 'parseFloat', 'isNaN', 'isFinite', 'encodeURI', 'decodeURI',
    'encodeURIComponent', 'decodeURIComponent', 'eval',

    # Timers
    'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval',
    'setImmediate', 'clearImmediate', 'queueMicrotask',

    # Web APIs
    'fetch', 'Response', 'Request', 'Headers', 'URL', 'URLSearchParams',
    'FormData', 'Blob', 'File', 'FileReader', 'AbortController', 'AbortSignal',

    # DOM (common)
    'document', 'window', 'navigator', 'location', 'history',
    'localStorage', 'sessionStorage', 'Element', 'HTMLElement', 'Event',

    # Node.js globals
    'process', 'Buffer', '__dirname', '__filename', 'module', 'exports', 'require',
}

# TypeScript built-in types
TS_BUILTINS: Set[str] = {
    # Primitive types
    'any', 'unknown', 'never', 'void', 'string', 'number', 'boolean', 'object',
    'symbol', 'bigint', 'undefined', 'null',

    # Utility types
    'Partial', 'Required', 'Readonly', 'Record', 'Pick', 'Omit',
    'Exclude', 'Extract', 'NonNullable', 'ReturnType', 'InstanceType',
    'Parameters', 'ConstructorParameters', 'ThisParameterType', 'OmitThisParameter',
    'ThisType', 'Uppercase', 'Lowercase', 'Capitalize', 'Uncapitalize',
    'Awaited',

    # Array/Object types
    'Array', 'ReadonlyArray', 'Tuple', 'Object',
}

# React built-in types and hooks
REACT_BUILTINS: Set[str] = {
    # React core
    'React', 'Component', 'PureComponent', 'Fragment',

    # Hooks
    'useState', 'useEffect', 'useContext', 'useReducer', 'useCallback',
    'useMemo', 'useRef', 'useImperativeHandle', 'useLayoutEffect',
    'useDebugValue', 'useDeferredValue', 'useTransition', 'useId',
    'useSyncExternalStore', 'useInsertionEffect',

    # Types
    'FC', 'FunctionComponent', 'ReactNode', 'ReactElement', 'JSX',
    'PropsWithChildren', 'RefObject', 'MutableRefObject',
}

# Combined builtins
ALL_BUILTINS = JS_BUILTINS | TS_BUILTINS | REACT_BUILTINS


class NodeBuilder(BaseNodeBuilder):
    """
    Handles creation and management of nodes in the code graph.

    Adapted for TypeScript/JavaScript and Tree-sitter.
    """

    def __init__(
        self,
        file_path: Path,
        source: str,
        repo_root: Path,
        language: str = "typescript",
        global_symbol_table: Optional[Dict[str, NodeInfo]] = None
    ):
        """
        Initialize the node builder.

        Args:
            file_path: Path to the file being analyzed
            source: Source code content
            repo_root: Root directory of the repository
            language: Programming language name
            global_symbol_table: Reference to global symbol table for cross-file resolution
        """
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
            Span object with line/column information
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

        Args:
            node: Tree-sitter node

        Returns:
            Source code text
        """
        if not node:
            return ""

        # Tree-sitter nodes have a 'text' attribute (bytes)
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
        """
        Generate stable ID for node.

        Args:
            kind: Node kind
            qname: Qualified name
            node: Tree-sitter node

        Returns:
            Stable unique identifier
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
        node: Any,
        **metadata
    ) -> NodeInfo:
        """
        Create a NodeInfo object.

        Args:
            kind: Type of the node
            qname: Fully qualified name
            name: Simple name
            node: Tree-sitter node
            **metadata: Additional metadata

        Returns:
            Created NodeInfo object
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
            info: Node to add

        Returns:
            The node (existing or newly added)
        """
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

        base_name = qname.split('.')[-1]

        # Check if it's a builtin
        if base_name in ALL_BUILTINS:
            # Normalize builtin names
            if base_name in JS_BUILTINS:
                qname = f"globalThis.{base_name}"
            elif base_name in TS_BUILTINS:
                qname = f"TypeScript.{base_name}"
            elif base_name in REACT_BUILTINS:
                qname = f"React.{base_name}"

        info = self.mk_node(
            NodeKind.EXTERNAL,
            qname=qname,
            name=qname.split(".")[-1],
            node=None
        )
        return self.ensure_node(info)

    def is_builtin(self, name: str) -> bool:
        """
        Check if a name is a built-in.

        Args:
            name: Name to check

        Returns:
            True if the name is a built-in
        """
        return name in ALL_BUILTINS

    def get_nodes(self) -> Dict[str, NodeInfo]:
        """Get all nodes created by this builder."""
        return self.nodes

    def get_symbol_table(self) -> Dict[str, NodeInfo]:
        """Get the local symbol table for this file."""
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
        node = kwargs.pop('node', None)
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
