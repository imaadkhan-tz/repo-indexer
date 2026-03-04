"""
TypeScript/JavaScript language analyzer.

Main analyzer class that orchestrates the analysis of TypeScript and JavaScript
source files using Tree-sitter for parsing.
"""

import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import tree_sitter_language_pack

from ...core.models import (
    NodeInfo, Edge, ContentNode, VectorNode, Issue, NodeKind, EdgeType
)
from ..base import BaseLanguageAnalyzer
from .builders import NodeBuilder, EdgeBuilder
from .analyzers import TypeScriptASTVisitor, TypeScriptImportResolver, ExportTracker
from .utils import TsConfigReader, PackageReader, ModuleResolver, TsConfig, PackageJson

logger = logging.getLogger(__name__)


class TypeScriptAnalyzer(BaseLanguageAnalyzer):
    """
    Analyzer for JavaScript and TypeScript files using Tree-sitter.

    This analyzer handles both JavaScript (.js, .jsx, .mjs, .cjs) and
    TypeScript (.ts, .tsx) files using appropriate Tree-sitter grammars.

    Features:
    - ES6+ syntax support
    - TypeScript type annotations
    - JSX/TSX support
    - Path alias resolution via tsconfig.json
    - CommonJS and ES6 module support
    """

    # Supported file extensions
    JAVASCRIPT_EXTENSIONS = ['.js', '.jsx', '.mjs', '.cjs']
    TYPESCRIPT_EXTENSIONS = ['.ts', '.tsx', '.mts', '.cts']
    ALL_EXTENSIONS = TYPESCRIPT_EXTENSIONS + JAVASCRIPT_EXTENSIONS

    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        source: str,
        detect_issues: bool = False,
        tsconfig: Optional[TsConfig] = None,
        package_json: Optional[PackageJson] = None,
    ):
        """
        Initialize the TypeScript/JavaScript analyzer.

        Args:
            repo_root: Root directory of the repository
            file_path: Path to the file being analyzed
            source: Source code content
            detect_issues: Whether to run issue detection
            tsconfig: Pre-parsed tsconfig.json (optional, will be loaded if not provided)
            package_json: Pre-parsed package.json (optional, will be loaded if not provided)
        """
        super().__init__(repo_root, file_path, source, detect_issues)

        # Determine language variant and parser grammar based on file extension
        ext = file_path.suffix.lower()
        if ext == '.tsx':
            self.language_variant = "typescript"
            parser_lang = "tsx"
        elif ext in ('.ts', '.mts', '.cts'):
            self.language_variant = "typescript"
            parser_lang = "typescript"
        else:
            self.language_variant = "javascript"
            parser_lang = "javascript"

        # Initialize Tree-sitter parser
        try:
            self.parser = tree_sitter_language_pack.get_parser(parser_lang)
        except Exception as e:
            logger.error(f"Failed to initialize Tree-sitter parser for {parser_lang}: {e}")
            raise

        # Load or use provided configuration
        self.tsconfig = tsconfig or TsConfigReader.find_and_parse(repo_root)
        self.package_json = package_json or PackageReader.find_and_parse(repo_root)

        # Initialize module resolver
        self.module_resolver = ModuleResolver(
            repo_root=repo_root,
            current_file=file_path,
            tsconfig=self.tsconfig,
            package_json=self.package_json
        )

        # Calculate module path for this file
        self.module_path = self._get_module_path()

        # Initialize builders
        self.node_builder = NodeBuilder(
            file_path=file_path,
            source=source,
            repo_root=repo_root,
            language=self.language_variant,
        )
        self.edge_builder = EdgeBuilder(language=self.language_variant)

        # Initialize import resolver and export tracker
        self.import_resolver = TypeScriptImportResolver(
            module_path=self.module_path,
            module_resolver=self.module_resolver,
        )
        self.export_tracker = ExportTracker(module_path=self.module_path)

        # Detectors will be initialized if detect_issues is True
        self.detectors: List[Any] = []
        if detect_issues:
            self._init_detectors()

    def _get_module_path(self) -> str:
        """
        Get the module path for the current file.

        Returns:
            Module path relative to repo root
        """
        try:
            relative = self.file_path.resolve().relative_to(self.repo_root.resolve())
            module_path = str(relative.with_suffix(''))
            return module_path.replace('\\', '/')
        except ValueError:
            return str(self.file_path)

    def _init_detectors(self) -> None:
        """Initialize issue detectors."""
        # Import here to avoid circular imports
        from .detectors import (
            ComplexityDetector,
            DocumentationDetector,
            LongFunctionDetector,
            TooManyParametersDetector,
        )

        self.detectors = [
            ComplexityDetector(threshold=10),
            DocumentationDetector(check_classes=True, check_functions=True),
            LongFunctionDetector(max_lines=50),
            TooManyParametersDetector(max_parameters=5),
        ]

    def get_language_name(self) -> str:
        """
        Return the name of the language this analyzer handles.

        Returns:
            Language name ('typescript' or 'javascript')
        """
        return self.language_variant

    def get_file_extensions(self) -> List[str]:
        """
        Return list of file extensions this analyzer handles.

        Returns:
            List of supported file extensions
        """
        return self.ALL_EXTENSIONS

    def set_global_symbol_table(self, global_symbol_table: Dict[str, NodeInfo]) -> None:
        """
        Set the global symbol table for cross-file reference resolution.

        Args:
            global_symbol_table: Reference to the graph builder's global symbol table
        """
        self.node_builder.global_symbol_table = global_symbol_table
        self.import_resolver.global_symbol_table = global_symbol_table

    def set_global_export_map(self, global_export_map: Dict[str, Any]) -> None:
        """
        Set the global export map for barrel file resolution.

        Args:
            global_export_map: Maps module paths to ExportTracker instances
        """
        self.import_resolver.global_export_map = global_export_map

    def analyze(
        self,
        embedder: Any = None,
        content_processor: Optional[Callable] = None,
    ) -> Tuple[
        Dict[str, NodeInfo],
        List[Edge],
        List[ContentNode],
        List[VectorNode],
        List[Issue],
    ]:
        """
        Analyze the source code and extract entities, relationships, and issues.

        Args:
            embedder: Optional embedder for generating semantic vectors
            content_processor: Optional callback to process content nodes
                before embedding generation (e.g., secret redaction)

        Returns:
            Tuple of (nodes, edges, contents, vectors, issues)
        """
        try:
            # Parse source code with Tree-sitter
            tree = self.parser.parse(bytes(self.source, 'utf-8'))

            if tree.root_node.has_error:
                logger.warning(f"Parse errors in {self.file_path}")

            # Create file and module nodes
            self._create_file_nodes(tree.root_node)

            # Visit AST and extract entities
            # This will be implemented in Phase 3 with TypeScriptASTVisitor
            self._visit_tree(tree.root_node)

            # Apply content processor (e.g., secret redaction) before embeddings
            if content_processor:
                content_processor(
                    self.edge_builder.get_contents(), self.source, str(self.file_path)
                )

            # Generate embeddings if embedder is provided
            if embedder:
                self._generate_embeddings(embedder)

            # Collect results
            self.nodes = self.node_builder.get_nodes()
            self.edges = self.edge_builder.get_edges()
            self.contents = self.edge_builder.get_contents()
            self.vectors = self.edge_builder.get_vectors()

            return (
                self.nodes,
                self.edges,
                self.contents,
                self.vectors,
                self.issues,
            )

        except Exception as e:
            logger.error(f"Analysis failed for {self.file_path}: {e}")
            raise

    def _create_file_nodes(self, root_node: Any) -> None:
        """
        Create FILE and MODULE nodes for the current file.

        Args:
            root_node: Tree-sitter root node
        """
        # Create FILE node
        file_qname = str(self.node_builder.relative_file_path)
        file_node = self.node_builder.mk_node(
            kind=NodeKind.FILE,
            qname=file_qname,
            name=self.file_path.name,
            node=root_node,
        )
        self.node_builder.ensure_node(file_node)

        # Create MODULE node
        module_node = self.node_builder.mk_node(
            kind=NodeKind.MODULE,
            qname=self.module_path,
            name=self.file_path.stem,
            node=root_node,
        )
        self.node_builder.ensure_node(module_node)

        # FILE contains MODULE
        self.edge_builder.add_edge(
            file_node.id,
            module_node.id,
            EdgeType.CONTAINS
        )

    def _visit_tree(self, root_node: Any) -> None:
        """
        Visit the Tree-sitter AST and extract entities.

        Args:
            root_node: Tree-sitter root node
        """
        # Create and run the AST visitor
        visitor = TypeScriptASTVisitor(
            file_path=self.file_path,
            source=self.source,
            node_builder=self.node_builder,
            edge_builder=self.edge_builder,
            import_resolver=self.import_resolver,
            export_tracker=self.export_tracker,
            module_path=self.module_path,
            detectors=self.detectors if self.detect_issues else [],
            repo_root=self.repo_root,
        )

        # Visit the AST
        visitor.visit(root_node)

        # Collect any issues from the visitor
        _, _, visitor_issues = visitor.get_results()
        self.issues.extend(visitor_issues)

        logger.debug(
            f"Analyzed {self.file_path}: "
            f"{len(self.node_builder.get_nodes())} nodes, "
            f"{len(self.edge_builder.get_edges())} edges"
        )

    def _generate_embeddings(self, embedder: Any) -> None:
        """
        Generate embeddings for content nodes.

        Args:
            embedder: Embedder instance for generating vectors
        """
        for content in self.edge_builder.get_contents():
            if content.text_for_embedding:
                try:
                    embedding = embedder.embed(content.text_for_embedding)
                    if embedding is not None:
                        self.edge_builder.add_vector(
                            content.id,
                            embedding,
                            embedder.model_name
                        )
                except Exception as e:
                    logger.warning(f"Failed to generate embedding: {e}")

    def get_export_tracker(self) -> 'ExportTracker':
        """
        Get the export tracker from the last analysis.

        Returns:
            ExportTracker with all exports discovered during analyze()
        """
        return self.export_tracker

    def get_module_path(self) -> str:
        """
        Get the module path for this file.

        Returns:
            Module path relative to repo root (e.g., "src/components/Button")
        """
        return self.module_path

    def extract_exports(self) -> 'ExportTracker':
        """
        Extract only exports from this file (for barrel file resolution).

        This is a lightweight analysis that only extracts export information,
        used in the first pass of two-pass analysis.

        Returns:
            ExportTracker with all exports from this file
        """
        # Parse the source
        tree = self.parser.parse(bytes(self.source, 'utf-8'))

        # Create a temporary export tracker for this extraction
        export_tracker = ExportTracker(module_path=self.module_path)

        # Create a temporary import resolver for module resolution
        import_resolver = TypeScriptImportResolver(
            module_path=self.module_path,
            module_resolver=self.module_resolver,
        )

        # Create a minimal visitor just for export extraction
        visitor = TypeScriptASTVisitor(
            file_path=self.file_path,
            source=self.source,
            node_builder=self.node_builder,
            edge_builder=self.edge_builder,
            import_resolver=import_resolver,
            export_tracker=export_tracker,
            module_path=self.module_path,
            detectors=[],
            repo_root=self.repo_root,
        )

        # Visit the AST to extract exports
        visitor.visit(tree.root_node)

        return export_tracker
