"""
Base classes for language-agnostic code analysis.

This module provides abstract base classes that should be implemented
for each programming language to enable code analysis.
"""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..core.models import NodeInfo, Edge, ContentNode, VectorNode, Issue, NodeKind, EdgeType


class BaseLanguageAnalyzer(ABC):
    """
    Base class for language-specific code analyzers.

    This is the main entry point for analyzing code in a specific language.
    Each language should implement its own analyzer by extending this class.
    
    Attributes:
        repo_root: Root directory of the repository
        file_path: Path to the file being analyzed
        source: Source code content
        detect_issues: Whether to run issue detection
        nodes: Dictionary of extracted code entities
        edges: List of relationships between entities
        contents: List of content nodes for documentation
        vectors: List of vector nodes for embeddings
        issues: List of detected code quality issues
    """

    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        source: str,
        detect_issues: bool = False
    ):
        """
        Initialize the analyzer.
        
        Args:
            repo_root: Root directory of the repository
            file_path: Path to the file being analyzed
            source: Source code content
            detect_issues: Whether to run issue detection
        """
        self.repo_root = repo_root
        self.file_path = file_path
        self.source = source
        self.detect_issues = detect_issues

        # Results storage
        self.nodes: Dict[str, NodeInfo] = {}
        self.edges: List[Edge] = []
        self.contents: List[ContentNode] = []
        self.vectors: List[VectorNode] = []
        self.issues: List[Issue] = []

    @abstractmethod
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
        
        This is the main method that orchestrates the entire analysis process.
        Implementations should:
        1. Parse the source code (e.g., build AST)
        2. Extract code entities (classes, functions, variables, etc.)
        3. Identify relationships (calls, imports, inheritance, etc.)
        4. Optionally detect code quality issues
        5. Apply content_processor (e.g., secret redaction) if provided
        6. Generate embeddings if embedder is provided

        Args:
            embedder: Optional embedder for generating semantic vectors
            content_processor: Optional callback to process content nodes
                before embedding generation. Called with
                (contents: List[ContentNode], source: str, file_path: str).

        Returns:
            Tuple of (nodes, edges, contents, vectors, issues)
        """
        pass

    @abstractmethod
    def get_language_name(self) -> str:
        """
        Return the name of the language this analyzer handles.
        
        Returns:
            Language name (e.g., 'python', 'javascript', 'java')
        """
        pass

    @abstractmethod
    def get_file_extensions(self) -> List[str]:
        """
        Return list of file extensions this analyzer handles.
        
        Returns:
            List of extensions (e.g., ['.py', '.pyx'] for Python)
        """
        pass

    def set_global_symbol_table(self, global_symbol_table: Dict[str, NodeInfo]) -> None:
        """
        Set the global symbol table for cross-file reference resolution.
        
        This is called by the pipeline to provide access to the global symbol
        table containing all entities from all analyzed files. Implementations
        should propagate this to their node builders.
        
        Args:
            global_symbol_table: Reference to the graph builder's global symbol table
        """
        # Default implementation - can be overridden if needed
        pass


class BaseASTVisitor(ABC):
    """
    Base class for AST (Abstract Syntax Tree) visitors.

    AST visitors traverse the parsed syntax tree and extract
    information about code entities and their relationships.
    """

    def __init__(self, file_path: Path, source: str, repo_root: Optional[Path] = None):
        """
        Initialize the AST visitor.

        Args:
            file_path: Path to the file being visited (absolute, kept for I/O)
            source: Source code content
            repo_root: Repository root for computing relative paths
        """
        self.file_path = file_path
        self.source_lines = source.splitlines(keepends=True)
        if repo_root:
            try:
                self.relative_file_path = file_path.relative_to(repo_root)
            except ValueError:
                self.relative_file_path = file_path
        else:
            self.relative_file_path = file_path

    @abstractmethod
    def visit(self, node: Any) -> None:
        """
        Visit the AST tree and extract information.
        
        Args:
            node: The root node of the AST
        """
        pass

    @abstractmethod
    def get_results(self) -> Tuple[Dict[str, NodeInfo], List[Edge], List[Issue]]:
        """
        Get the results of the AST traversal.
        
        Returns:
            Tuple of (nodes, edges, issues)
        """
        pass


class BaseNodeBuilder(ABC):
    """
    Base class for building code entity nodes.

    Node builders are responsible for creating structured representations
    of code entities (modules, classes, functions, variables, etc.) with
    all necessary metadata.
    """

    def __init__(self, file_path: Path, repo_root: Optional[Path] = None):
        """
        Initialize the node builder.

        Args:
            file_path: Path to the file being analyzed (absolute, kept for I/O)
            repo_root: Repository root for computing relative paths
        """
        self.file_path = file_path
        if repo_root:
            try:
                self.relative_file_path = file_path.relative_to(repo_root)
            except ValueError:
                self.relative_file_path = file_path
        else:
            self.relative_file_path = file_path
        self.nodes: Dict[str, NodeInfo] = {}
        self.symbol_table: Dict[str, NodeInfo] = {}
        self.global_symbol_table: Dict[str, NodeInfo] = {}

    @abstractmethod
    def create_node(
        self,
        kind: NodeKind,
        name: str,
        qualified_name: str,
        **kwargs
    ) -> NodeInfo:
        """
        Create a new code entity node.
        
        Args:
            kind: Type of the node (e.g., CLASS, FUNCTION, VARIABLE)
            name: Simple name of the entity
            qualified_name: Fully qualified name
            **kwargs: Additional language-specific attributes
        
        Returns:
            Created NodeInfo object
        """
        pass

    @abstractmethod
    def generate_node_id(self, qualified_name: str, kind: NodeKind) -> str:
        """
        Generate a unique ID for a node.
        
        Args:
            qualified_name: Fully qualified name of the entity
            kind: Type of the node
        
        Returns:
            Unique node identifier
        """
        pass

    def ensure_node(self, node: NodeInfo) -> NodeInfo:
        """
        Add a node to the builder if it doesn't exist, or return existing.
        
        Args:
            node: Node to add
        
        Returns:
            The node (either newly added or existing)
        """
        if node.id not in self.nodes:
            self.nodes[node.id] = node
            # Add to symbol table if it has a qualified name (not EXTERNAL)
            if node.qname and node.kind != NodeKind.EXTERNAL:
                self.symbol_table[node.qname] = node
        return self.nodes[node.id]

    def get_nodes(self) -> Dict[str, NodeInfo]:
        """Get all nodes created by this builder."""
        return self.nodes

    def get_symbol_table(self) -> Dict[str, NodeInfo]:
        """Get the local symbol table for this file."""
        return self.symbol_table


class BaseEdgeBuilder(ABC):
    """
    Base class for building relationship edges.
    
    Edge builders create relationships between code entities such as
    function calls, imports, inheritance, variable references, etc.
    """

    def __init__(self, language: str = "unknown"):
        """
        Initialize the edge builder.
        
        Args:
            language: Programming language name
        """
        self.edges: List[Edge] = []
        self.contents: List[ContentNode] = []
        self.vectors: List[VectorNode] = []
        self.language = language

    @abstractmethod
    def create_edge(
        self,
        source_id: str,
        target_id: str,
        edge_type: EdgeType,
        **kwargs
    ) -> Edge:
        """
        Create a relationship edge between two nodes.
        
        Args:
            source_id: ID of the source node
            target_id: ID of the target node
            edge_type: Type of relationship
            **kwargs: Additional edge metadata
        
        Returns:
            Created Edge object
        """
        pass

    @abstractmethod
    def add_edge(
        self,
        source_id: str,
        target_id: str,
        edge_type: EdgeType,
        **kwargs
    ) -> None:
        """
        Create and add an edge to the edge list.
        
        Args:
            source_id: ID of the source node
            target_id: ID of the target node
            edge_type: Type of relationship
            **kwargs: Additional edge metadata
        """
        pass

    def get_edges(self) -> List[Edge]:
        """Get all edges created by this builder."""
        return self.edges

    def get_contents(self) -> List[ContentNode]:
        """Get all content nodes (code + documentation)."""
        return self.contents

    def get_vectors(self) -> List[VectorNode]:
        """Get all vector nodes (embeddings)."""
        return self.vectors


class BaseImportResolver(ABC):
    """
    Base class for import/dependency resolution.
    
    Each language has different import mechanisms. This base class
    provides a common interface for resolving imports.
    """

    def __init__(self, module_name: str):
        """
        Initialize the import resolver.
        
        Args:
            module_name: Name of the current module
        """
        self.module_name = module_name
        self.global_symbol_table: Optional[Dict[str, NodeInfo]] = None

    @abstractmethod
    def add_import(
        self,
        name: str,
        alias: Optional[str] = None,
        **kwargs
    ) -> None:
        """
        Register an import statement.
        
        Args:
            name: Name or path being imported
            alias: Optional alias for the import
            **kwargs: Additional language-specific import details
        """
        pass

    @abstractmethod
    def resolve(self, identifier: str) -> Optional[str]:
        """
        Resolve an identifier to its full qualified name.
        
        Args:
            identifier: The identifier to resolve
        
        Returns:
            Fully qualified name if resolved, None otherwise
        """
        pass

    @abstractmethod
    def get_all_imports(self) -> List[str]:
        """
        Get all imported modules/packages.
        
        Returns:
            List of imported module names
        """
        pass

    def set_global_symbol_table(self, global_symbol_table: Dict[str, NodeInfo]) -> None:
        """
        Set the global symbol table for cross-file reference resolution.
        
        Args:
            global_symbol_table: Reference to the global symbol table
        """
        self.global_symbol_table = global_symbol_table

    def resolve_with_global_context(
        self, identifier: str
    ) -> Optional[Tuple[str, Optional[NodeInfo]]]:
        """
        Resolve an identifier using both local imports and global symbol table.
        
        Args:
            identifier: The identifier to resolve
            
        Returns:
            Tuple of (qualified_name, node_info) if found, None otherwise
        """
        # First try local resolution
        local_qname = self.resolve(identifier)
        
        # Check global symbol table
        if self.global_symbol_table:
            if local_qname and local_qname in self.global_symbol_table:
                return (local_qname, self.global_symbol_table[local_qname])
            
            # Try searching by simple name
            for qname, node_info in self.global_symbol_table.items():
                if qname.endswith(f'.{identifier}') or qname == identifier:
                    return (qname, node_info)
        
        # Return local resolution result without node info
        if local_qname:
            return (local_qname, None)
        
        return None


class BaseReferenceTracker(ABC):
    """
    Base class for tracking references to code entities.

    Reference trackers analyze how often entities are referenced, which can
    then be used for ranking, analytics, or pruning decisions.
    """

    def __init__(self):
        """Initialize the reference tracker."""
        self.references: Dict[str, int] = {}

    @abstractmethod
    def record_reference(self, qualified_name: str) -> None:
        """
        Record a reference to an entity.

        Args:
            qualified_name: Fully qualified name of the referenced entity
        """
        pass

    @abstractmethod
    def get_reference_count(self, qualified_name: str) -> int:
        """
        Get the number of references to an entity.

        Args:
            qualified_name: Fully qualified name of the entity

        Returns:
            Number of references
        """
        pass

    @abstractmethod
    def get_top_references(self, limit: int = 10) -> List[Tuple[str, int]]:
        """
        Get the most referenced entities.

        Args:
            limit: Maximum number of results to return

        Returns:
            List of (qualified_name, count) tuples
        """
        pass


class BaseIssueDetector(ABC):
    """
    Base class for code quality issue detectors.

    Issue detectors can be language-specific or language-agnostic.
    They analyze code entities and report potential issues.
    """

    def __init__(self):
        """Initialize the issue detector."""
        self.issues: List[Issue] = []

    @abstractmethod
    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect issues in a code node.
        
        Args:
            node: AST node or other code representation to analyze
            context: Additional context information including:
                - file: Path to the file being analyzed
                - span: Location in the file (line/column)
                - entity_id: Unique ID of the entity
                - qname: Qualified name of the entity
                - language: Programming language
        
        Returns:
            List of detected issues (can be empty)
        """
        pass

    @abstractmethod
    def get_name(self) -> str:
        """
        Return the name of this detector.
        
        Returns:
            Detector name (e.g., 'ComplexityDetector')
        """
        pass

    @abstractmethod
    def get_supported_languages(self) -> List[str]:
        """
        Return list of supported programming languages.
        
        Return an empty list to indicate the detector supports all languages.
        
        Returns:
            List of supported language names, or empty list for all languages
        """
        pass

    def is_language_supported(self, language: str) -> bool:
        """Check if a language is supported by this detector."""
        supported = self.get_supported_languages()
        if not supported:
            return True
        return language.lower() in [lang.lower() for lang in supported]

    def get_description(self) -> str:
        """Return a description of what this detector checks for."""
        return self.__doc__ or "No description available"
