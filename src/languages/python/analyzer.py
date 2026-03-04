"""
Python AST analyzer.

Analyzes Python source code using the Abstract Syntax Tree (AST) to extract
code structure, dependencies, and metrics.

This module has been refactored into smaller components for better maintainability:
- builders/: Node and edge builders
- analyzers/: AST visitor, import resolver, reference tracker
"""

import ast
import logging
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from ..base import BaseLanguageAnalyzer
from ...core.models import (
    NodeInfo, Edge, ContentNode, VectorNode, Issue,
    NodeKind, EdgeType
)
from .analyzers import PythonImportResolver, ReferenceTracker, PythonASTVisitor
from .builders import NodeBuilder, EdgeBuilder
from .utils import rel_module_name


logger = logging.getLogger(__name__)


class PythonAnalyzer(BaseLanguageAnalyzer):
    """
    Python AST analyzer for code intelligence.
    
    This class analyzes Python source code by parsing it into an AST and
    extracting various code entities (modules, classes, functions, variables)
    along with their relationships (imports, calls, inheritance, etc.).
    
    The analyzer is now refactored into modular components:
    - NodeBuilder: Handles node creation and management
    - EdgeBuilder: Handles edge/relationship creation
    - PythonASTVisitor: Handles AST traversal and visiting
    
    Attributes:
        module_qname: Fully qualified module name
        module_doc: Module-level docstring
        module_node: NodeInfo for the module
        file_node: NodeInfo for the file
        imports: Import resolver for tracking dependencies
        node_builder: Builder for creating and managing nodes
        edge_builder: Builder for creating edges and content
        reference_tracker: Tracker for analyzing reference statistics
    """

    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        source: str,
        detect_issues: bool = False,
        issue_detectors: Optional[List] = None
    ):
        """
        Initialize the Python analyzer.
        
        Args:
            repo_root: Root directory of the repository
            file_path: Path to the Python file being analyzed
            source: Source code content
            detect_issues: Whether to run issue detection
            issue_detectors: Optional list of issue detector instances
        """
        super().__init__(repo_root, file_path, source, detect_issues)

        self.module_qname = rel_module_name(repo_root, file_path)
        self.module_doc: Optional[str] = None
        self.module_node: Optional[NodeInfo] = None
        self.file_node: Optional[NodeInfo] = None

        # Python-specific state
        self.imports = PythonImportResolver(self.module_qname)
        
        # Initialize builders
        # global_symbol_table will be set later via set_global_symbol_table()
        self.node_builder = NodeBuilder(
            file_path=file_path,
            source=source,
            repo_root=repo_root,
            language=self.get_language_name(),
            global_symbol_table=None  # Will be set after initialization
        )
        
        self.edge_builder = EdgeBuilder(language=self.get_language_name())
        
        # Reference tracker for post-analysis statistics
        self.reference_tracker: Optional[ReferenceTracker] = None

        # Issue detectors
        self.detectors = issue_detectors or []

    def get_language_name(self) -> str:
        """Return the language name."""
        return "python"

    def get_file_extensions(self) -> List[str]:
        """Return supported file extensions."""
        return [".py", ".pyx", ".pyi"]
    
    def set_global_symbol_table(self, global_symbol_table: Dict[str, NodeInfo]) -> None:
        """
        Set the global symbol table for cross-file reference resolution.
        
        Args:
            global_symbol_table: Reference to the graph builder's global symbol table
        """
        self.node_builder.global_symbol_table = global_symbol_table
        self.imports.set_global_symbol_table(global_symbol_table)

    def analyze(
        self,
        embedder=None,
        content_processor: Optional[Callable] = None,
    ) -> Tuple[
        Dict[str, NodeInfo],
        List[Edge],
        List[ContentNode],
        List[VectorNode],
        List[Issue],
    ]:
        """
        Analyze the Python file.

        Main entry point that parses the file, walks the AST, and extracts
        all code entities and relationships.

        Args:
            embedder: Optional embedder for generating vector embeddings
            content_processor: Optional callback to process content nodes
                before embedding generation (e.g., secret redaction)

        Returns:
            Tuple of (nodes, edges, contents, vectors, issues)

        Raises:
            SyntaxError: If the Python file has syntax errors
        """
        try:
            tree = ast.parse(self.source, filename=str(self.file_path))
        except SyntaxError as e:
            raise SyntaxError(f"Syntax error in {self.file_path}: {e}")

        # Add parent references to all nodes for context-aware visiting
        self._add_parent_references(tree)

        self.module_doc = ast.get_docstring(tree)

        # Create file and module nodes
        self.file_node = self.node_builder.mk_node(
            kind=NodeKind.FILE,
            qname=str(self.node_builder.relative_file_path),
            name=self.file_path.name,
            node=None,
            lines=len(self.source.splitlines()),
        )

        self.module_node = self.node_builder.mk_node(
            kind=NodeKind.MODULE,
            qname=self.module_qname,
            name=self.module_qname.split(".")[-1],
            node=None,
        )

        # Initialize nodes with file and module
        self.node_builder.ensure_node(self.file_node)
        self.node_builder.ensure_node(self.module_node)

        self.edge_builder.add_edge(self.file_node.id, self.module_node.id, EdgeType.DECLARES)
        self.edge_builder.add_edge(self.module_node.id, self.file_node.id, EdgeType.DEFINES)
        
        self.edge_builder.add_content(
            self.file_node.id,
            self.file_node.kind,
            self.file_node.qname,
            self.file_node.file,
            code=self.source,
            docstring=""
        )
        self.edge_builder.add_content(
            self.module_node.id,
            self.module_node.kind,
            self.module_node.qname,
            self.module_node.file,
            code=self.source,
            docstring=self.module_doc or ""
        )

        # Create and run AST visitor
        visitor = PythonASTVisitor(
            repo_root=self.repo_root,
            file_path=self.file_path,
            source=self.source,
            module_qname=self.module_qname,
            node_builder=self.node_builder,
            edge_builder=self.edge_builder,
            imports=self.imports,
            module_node=self.module_node,
            detect_issues=self.detect_issues,
            issue_detectors=self.detectors
        )
        
        # Visit the AST (uses BaseASTVisitor.visit method)
        visitor.visit(tree)

        # Get results from visitor (uses BaseASTVisitor.get_results method)
        visited_nodes, visited_edges, visited_issues = visitor.get_results()
        
        # Also get results from builders (which may have additional data)
        self.nodes = self.node_builder.get_nodes()
        self.edges = self.edge_builder.get_edges()
        self.contents = self.edge_builder.get_contents()
        self.vectors = self.edge_builder.get_vectors()
        self.issues = visited_issues

        # Initialize reference tracker and analyze relationships
        self.reference_tracker = ReferenceTracker()
        self.reference_tracker.add_edges(self.edges, self.nodes)
        
        # Log reference statistics
        ref_stats = self.reference_tracker.get_reference_statistics(self.nodes)
        logger.debug(
            f"Reference stats for {self.file_path.name}: "
            f"Calls={ref_stats['total_calls']}, Uses={ref_stats['total_uses']}, "
            f"References={ref_stats['total_references']}, Imports={ref_stats['total_imports']}"
        )

        # Apply content processor (e.g., secret redaction) before embeddings
        if content_processor:
            content_processor(self.contents, self.source, str(self.file_path))

        # Generate embeddings if requested
        if embedder:
            self._generate_embeddings(embedder)

        # Log comprehensive edge statistics
        edge_stats = self.edge_builder.get_edge_statistics()
        if edge_stats:
            # logger.info(
            #     f"File {self.file_path.name}: Created {len(self.edges)} edges - "
            #     f"{dict(sorted(edge_stats.items(), key=lambda x: x[1], reverse=True))}"
            # )
            logger.debug(f"  Nodes: {len(self.nodes)}, Contents: {len(self.contents)}, "
                        f"Vectors: {len(self.vectors)}, Issues: {len(self.issues)}")

        return self.nodes, self.edges, self.contents, self.vectors, self.issues

    def _add_parent_references(self, node: ast.AST, parent: Optional[ast.AST] = None):
        """
        Add parent references to AST nodes for context-aware visiting.
        
        Args:
            node: AST node to add parent reference to
            parent: Parent node
        """
        node._parent = parent  # type: ignore
        for child in ast.iter_child_nodes(node):
            self._add_parent_references(child, node)

    def _generate_embeddings(self, embedder):
        """
        Generate vector embeddings for content nodes.
        
        Args:
            embedder: Embedder instance for generating vectors
        """
        for content in self.contents:
            text = content.text_for_embedding.strip()
            if not text:
                continue

            try:
                vec = embedder.embed(text)
                if vec is not None and len(vec) > 0:
                    self.edge_builder.add_vector(
                        content_id=content.id,
                        embedding=vec.tolist(),
                        model_name=embedder.model_name
                    )
            except Exception as e:
                logger.warning(f"Failed to generate embedding for {content.owner_kind} {content.owner_qname}: {e}")
