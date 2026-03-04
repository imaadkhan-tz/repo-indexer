"""
C# Analyzer implementation.

Analyzes C# source code using Tree-sitter.
"""

import logging
from pathlib import Path
from typing import Callable, Dict, List, Tuple, Optional

import tree_sitter_language_pack

from ..base import BaseLanguageAnalyzer
from ...core.models import (
    NodeInfo, Edge, ContentNode, VectorNode, Issue,
    NodeKind, EdgeType
)
from .analyzers import CsharpASTVisitor, CsharpImportResolver
from .analyzers.reference_tracker import ReferenceTracker
from .builders import NodeBuilder, EdgeBuilder
from .detectors import (
    ComplexityDetector,
    DocumentationDetector,
    LongFunctionDetector,
    TooManyParametersDetector,
)

logger = logging.getLogger(__name__)


class CsharpAnalyzer(BaseLanguageAnalyzer):
    """
    C# analyzer using Tree-sitter.
    """

    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        source: str,
        detect_issues: bool = False
    ):
        super().__init__(repo_root, file_path, source, detect_issues)
        
        self.parser = tree_sitter_language_pack.get_parser("csharp")
        self.language_name = "csharp"
        
        # Initialize builders
        self.node_builder = NodeBuilder(
            file_path=file_path,
            source=source,
            repo_root=repo_root,
            language=self.language_name,
            global_symbol_table=None  # Will be set after initialization
        )
        self.edge_builder = EdgeBuilder(language=self.language_name)
        
        # Import resolver
        # We don't have module_qname logic for C# like Python (file path != namespace)
        # So we start with empty namespace
        self.imports = CsharpImportResolver(namespace="")
        
        # Initialize detectors if issue detection is enabled
        self.detectors = []
        if detect_issues:
            self.detectors = [
                ComplexityDetector(threshold=10),
                DocumentationDetector(check_classes=True, check_methods=True),
                LongFunctionDetector(max_lines=50),
                TooManyParametersDetector(max_parameters=5),
            ]

    def get_language_name(self) -> str:
        return "csharp"

    def get_file_extensions(self) -> List[str]:
        return [".cs"]
    
    def set_global_symbol_table(self, global_symbol_table: Dict[str, NodeInfo]) -> None:
        """
        Set the global symbol table for cross-file reference resolution.
        
        Args:
            global_symbol_table: Reference to the graph builder's global symbol table
        """
        self.node_builder.global_symbol_table = global_symbol_table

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
        """Analyze C# file."""
        try:
            tree = self.parser.parse(bytes(self.source, "utf8"))
        except Exception as e:
            logger.error(f"Failed to parse C# file {self.file_path}: {e}")
            return {}, [], [], [], []

        # Create file node
        file_node = self.node_builder.mk_node(
            kind=NodeKind.FILE,
            qname=str(self.node_builder.relative_file_path),
            name=self.file_path.name,
            node=None, # Tree-sitter root node doesn't map perfectly to file node span sometimes
            lines=len(self.source.splitlines())
        )
        self.node_builder.ensure_node(file_node)

        # Create module node (conceptually the file/assembly for now)
        # In C#, modules are assemblies, but for graph purposes we can treat file as module container
        # or just use namespace nodes. For consistency with Python analyzer, let's create a "Module" node
        # representing the file's primary namespace or just the file itself as a container.
        module_qname = str(self.node_builder.relative_file_path)  # Simplified
        module_node = self.node_builder.mk_node(
            kind=NodeKind.MODULE,
            qname=module_qname,
            name=self.file_path.stem,
            node=None
        )
        self.node_builder.ensure_node(module_node)
        
        self.edge_builder.add_edge(file_node.id, module_node.id, EdgeType.DECLARES)
        self.edge_builder.add_edge(module_node.id, file_node.id, EdgeType.DEFINES)
        
        # Add content nodes for file and module
        self.edge_builder.add_content(
            file_node.id,
            file_node.kind,
            file_node.qname,
            file_node.file,
            code=self.source,
            docstring=""
        )
        self.edge_builder.add_content(
            module_node.id,
            module_node.kind,
            module_node.qname,
            module_node.file,
            code=self.source,
            docstring=""
        )

        # Visit tree
        visitor = CsharpASTVisitor(
            repo_root=self.repo_root,
            file_path=self.file_path,
            source=self.source,
            node_builder=self.node_builder,
            edge_builder=self.edge_builder,
            imports=self.imports,
            module_node=module_node,
            issue_detectors=self.detectors,
            detect_issues=self.detect_issues,
        )
        # Use BaseASTVisitor.visit method
        visitor.visit(tree.root_node)

        # Get results from visitor (uses BaseASTVisitor.get_results method)
        visited_nodes, visited_edges, visited_issues = visitor.get_results()
        
        # Get results from builders
        self.nodes = self.node_builder.get_nodes()
        self.contents = self.edge_builder.get_contents()
        self.issues = visited_issues
        
        # Initialize reference tracker and analyze references
        reference_tracker = ReferenceTracker()
        reference_tracker.add_edges(self.edge_builder.get_edges(), self.nodes)
        
        # Note: detectors are now called during AST visiting (like Python),
        # so we don't need to run them again here on all nodes

        # Apply content processor (e.g., secret redaction) before embeddings
        if content_processor:
            content_processor(self.contents, self.source, str(self.file_path))

        # Embeddings - must add vectors before getting vectors list
        if embedder:
            for content in self.contents:
                text = content.text_for_embedding.strip()
                if text:
                    try:
                        vec = embedder.embed(text)
                        if vec is not None:
                            self.edge_builder.add_vector(
                                content.id,
                                vec.tolist(),
                                embedder.model_name
                            )
                    except Exception:
                        pass
        
        # Get edges and vectors AFTER embedding generation (add_vector also creates INDEXES edges)
        self.edges = self.edge_builder.get_edges()
        self.vectors = self.edge_builder.get_vectors()

        return self.nodes, self.edges, self.contents, self.vectors, self.issues
