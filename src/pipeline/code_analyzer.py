"""
Code analyzer for parsing source files using the language system.

This module orchestrates language-specific analyzers to parse code
and build the knowledge graph with cross-file reference resolution.
"""

import asyncio
import fnmatch
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from tqdm import tqdm

from ..core.models import NodeInfo, Edge, ContentNode, VectorNode, Issue, NodeKind, EdgeType
from ..core.models.base import Span
from ..core.models.enums import IssueCategory, IssueSeverity
from ..core.utils import read_file_content, sha1_text
from ..graph import GraphBuilder
from ..languages import AnalyzerFactory, DetectorFactory, get_registry
from ..security import SecretScanner, SecretRedactor
from ..utils.settings import settings

logger = logging.getLogger(__name__)

# Directories to skip during file discovery
SKIP_DIRECTORIES = {
    "__pycache__",
    "node_modules",
    ".git",
    ".svn",
    ".hg",
    "venv",
    ".venv",
    "env",
    ".env",
    "dist",
    "build",
    "target",
    ".idea",
    ".vscode",
    "coverage",
    ".nyc_output",
    ".pytest_cache",
    ".mypy_cache",
    "egg-info",
    ".eggs",
    ".tox",
    "htmlcov",
    # Frontend framework build/cache directories
    ".next",
    ".nuxt",
    ".turbo",
    ".angular",
    ".svelte-kit",
    "out",
    ".cache",
    ".parcel-cache",
    "storybook-static",
    ".output",
    # Java build/cache directories
    ".gradle",
    ".mvn",
    "generated-sources",
    "generated-test-sources",
    "apt_generated",
    "generated",
    "bin",
}


class CodeAnalyzer:
    """
    Orchestrates code analysis using language-specific analyzers.
    
    This class provides:
    - File discovery across multiple languages
    - Two-pass analysis for cross-file reference resolution
    - Integration with the GraphBuilder for symbol table management
    """

    def __init__(self, embedder: Any = None):
        """
        Initialize the code analyzer.
        
        Args:
            embedder: Optional embedder for generating vector embeddings
        """
        self._embedder = embedder
        self._registry = get_registry()
        self._secret_scanning_enabled = settings.secret_scanning_enabled
        self._secret_scanner = SecretScanner() if self._secret_scanning_enabled else None
        self._secret_redactor = SecretRedactor() if self._secret_scanning_enabled else None

    async def discover_files(
        self,
        repo_path: Path,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        """
        Discover source files in a repository.
        
        Args:
            repo_path: Path to the repository
            
        Returns:
            Tuple of (file_info_list, language_counts)
        """
        files = []
        language_counts = {}

        loop = asyncio.get_running_loop()

        def scan_files():
            # Load tsconfig for include/exclude filtering of JS/TS files
            tsconfig = self._load_tsconfig(repo_path)
            ts_js_extensions = {'.ts', '.tsx', '.mts', '.cts', '.js', '.jsx', '.mjs', '.cjs'}

            # Get all supported extensions
            for language in self._registry.get_supported_languages():
                extensions = self._registry.get_extensions_for_language(language)

                for ext in extensions:
                    for file_path in repo_path.rglob(f"*{ext}"):
                        # Skip directories we don't want
                        if any(skip in file_path.parts for skip in SKIP_DIRECTORIES):
                            continue

                        # Apply tsconfig include/exclude filtering for JS/TS files
                        if ext in ts_js_extensions and tsconfig:
                            relative_path_str = str(file_path.relative_to(repo_path)).replace('\\', '/')
                            if not self._matches_tsconfig_filters(relative_path_str, tsconfig):
                                continue

                        try:
                            stat = file_path.stat()
                            relative_path = str(file_path.relative_to(repo_path))

                            # Calculate file hash with streaming to avoid OOM on large files
                            h = hashlib.sha256()
                            with open(file_path, "rb") as fh:
                                while chunk := fh.read(65536):
                                    h.update(chunk)
                            file_hash = h.hexdigest()

                            files.append({
                                "path": relative_path,
                                "absolute_path": str(file_path),
                                "language": language,
                                "size": stat.st_size,
                                "hash": file_hash,
                            })

                            language_counts[language] = language_counts.get(language, 0) + 1

                        except Exception as e:
                            logger.warning(f"Failed to process file {file_path}: {e}")

            return files, language_counts

        return await loop.run_in_executor(None, scan_files)

    @staticmethod
    def _load_tsconfig(repo_path: Path) -> Optional[Any]:
        """Load tsconfig.json for include/exclude filtering."""
        try:
            from ..languages.typescript.utils import TsConfigReader
            return TsConfigReader.find_and_parse(repo_path)
        except Exception:
            return None

    @staticmethod
    def _matches_tsconfig_filters(relative_path: str, tsconfig: Any) -> bool:
        """
        Check if a file path matches tsconfig include/exclude patterns.

        If include is specified, the file must match at least one include pattern.
        If exclude is specified, the file must not match any exclude pattern.
        If neither is specified, the file is included.

        Args:
            relative_path: File path relative to repo root (forward slashes)
            tsconfig: Parsed TsConfig object

        Returns:
            True if the file should be included
        """
        # If exclude patterns are defined, check if file matches any
        if tsconfig.exclude:
            for pattern in tsconfig.exclude:
                if fnmatch.fnmatch(relative_path, pattern):
                    return False

        # If include patterns are defined, file must match at least one
        if tsconfig.include:
            for pattern in tsconfig.include:
                if fnmatch.fnmatch(relative_path, pattern):
                    return True
            return False

        # No include/exclude defined - include everything
        return True

    @staticmethod
    def _scan_tsconfigs(repo_path: Path) -> Dict[str, Any]:
        """
        Scan the repository for all tsconfig.json files and build a
        directory-to-config map for monorepo support.

        Each file being analyzed will use the tsconfig.json from its
        nearest ancestor directory.

        Args:
            repo_path: Repository root path

        Returns:
            Dict mapping directory paths (str) to parsed TsConfig objects
        """
        try:
            from ..languages.typescript.utils import TsConfigReader
        except Exception:
            return {}

        tsconfig_map: Dict[str, Any] = {}

        for config_path in repo_path.rglob('tsconfig.json'):
            # Skip node_modules and other excluded directories
            if any(skip in config_path.parts for skip in SKIP_DIRECTORIES):
                continue

            try:
                config = TsConfigReader.parse(config_path, repo_path)
                config_dir = str(config_path.parent.resolve())
                tsconfig_map[config_dir] = config
            except Exception as e:
                logger.warning(f"Failed to parse {config_path}: {e}")

        # Also scan jsconfig.json for JS-only projects
        for config_path in repo_path.rglob('jsconfig.json'):
            if any(skip in config_path.parts for skip in SKIP_DIRECTORIES):
                continue

            config_dir = str(config_path.parent.resolve())
            if config_dir not in tsconfig_map:
                try:
                    config = TsConfigReader.parse(config_path, repo_path)
                    tsconfig_map[config_dir] = config
                except Exception as e:
                    logger.warning(f"Failed to parse {config_path}: {e}")

        if tsconfig_map:
            logger.info(f"Found {len(tsconfig_map)} tsconfig.json files in repository")

        return tsconfig_map

    @staticmethod
    def _find_nearest_tsconfig(file_path: Path, repo_path: Path, tsconfig_map: Dict[str, Any]) -> Optional[Any]:
        """
        Find the nearest ancestor tsconfig.json for a given file.

        Walks up from the file's directory to the repo root, returning
        the first matching tsconfig from the map.

        Args:
            file_path: Absolute path to the file
            repo_path: Repository root path
            tsconfig_map: Directory-to-TsConfig map from _scan_tsconfigs

        Returns:
            TsConfig for the nearest ancestor directory, or None
        """
        if not tsconfig_map:
            return None

        current = file_path.parent.resolve()
        repo_root = repo_path.resolve()

        while True:
            dir_str = str(current)
            if dir_str in tsconfig_map:
                return tsconfig_map[dir_str]

            if current == repo_root or current == current.parent:
                break
            current = current.parent

        return None

    async def analyze_repository(
        self,
        repo_path: Path,
        files: List[Dict[str, Any]],
        detect_issues: bool = False,
        repo_namespace: Optional[str] = None,
        task_id: Optional[str] = None,
        existing_builder: Optional[GraphBuilder] = None,
    ) -> GraphBuilder:
        """
        Analyze a repository using two-pass approach.

        Pass 1: Build symbol table by analyzing all files
        Pass 2: Resolve cross-file references using global symbol table

        Args:
            repo_path: Path to the repository root
            files: List of file info dictionaries from discover_files
            detect_issues: Whether to run issue detection
            repo_namespace: Optional namespace for the repository
            task_id: Optional task UUID string for per-task isolation
            existing_builder: Optional pre-populated builder (for incremental mode)

        Returns:
            GraphBuilder with complete analysis results
        """
        namespace = repo_namespace or str(repo_path)
        builder = existing_builder or GraphBuilder(repo_namespace=namespace)
        if not builder.repo_namespace:
            builder.repo_namespace = namespace

        # Create REPOSITORY root node (like poc-ref)
        self._add_repository_node(builder, repo_path, namespace, task_id=task_id)

        # Pre-scan tsconfig.json files for monorepo support
        tsconfig_map = self._scan_tsconfigs(repo_path)

        # Group files by language
        files_by_language: Dict[str, List[Dict]] = {}
        for file_info in files:
            lang = file_info["language"]
            if lang not in files_by_language:
                files_by_language[lang] = []
            files_by_language[lang].append(file_info)

        # Pass 1: Build symbol table
        logger.info("Pass 1: Building global symbol table...")
        for language, lang_files in files_by_language.items():
            await self._analyze_language_files(
                repo_path=repo_path,
                files=lang_files,
                language=language,
                builder=builder,
                detect_issues=detect_issues,
                pass_number=1,
                tsconfig_map=tsconfig_map,
                task_id=task_id,
            )

        logger.info(f"Pass 1 complete: {builder.get_symbol_table_size()} symbols in global table")

        # Resolve barrel file exports (JS/TS specific)
        if builder.global_export_map:
            builder.resolve_barrel_exports()
            builder.resolve_barrel_edges()

        # Clean up orphaned placeholders
        builder.cleanup_orphaned_placeholders()

        logger.info(f"Analysis complete: {builder.metrics.total_files} files processed")

        if self._secret_scanning_enabled:
            secret_count = sum(
                1 for issue in builder.issues
                if issue.category == IssueCategory.SECRET_DETECTED
            )
            if secret_count == 0:
                logger.info("No secrets detected across all files")

        return builder
    
    def _add_repository_node(
        self,
        builder: GraphBuilder,
        repo_path: Path,
        repo_namespace: str,
        task_id: Optional[str] = None,
    ) -> None:
        """
        Add a REPOSITORY root node to the graph.

        Creates a top-level repository node that serves as the root
        of the code graph.

        Args:
            builder: Graph builder to add the node to
            repo_path: Path to the repository
            repo_namespace: Repository namespace/URL
            task_id: Task UUID string for per-task isolation
        """
        repo_name = repo_path.name
        repo_url = repo_namespace

        # Create repository node — include task_id in hash for per-task isolation
        repo_id = sha1_text(f"REPOSITORY|{repo_url}|{task_id}")
        repo_node = NodeInfo(
            id=repo_id,
            kind=NodeKind.REPOSITORY,
            qname=repo_url,
            name=repo_name,
            file="",
            language="",
            hash="",
            metadata={
                "repo_url": repo_url,
            }
        )
        
        # Add to graph
        nodes = {repo_id: repo_node}
        edges = []
        contents = []
        vectors = []
        issues = []
        
        builder.add_analysis(nodes, edges, contents, vectors, issues)
        logger.info(f"Added repository node: {repo_name}")

    async def _analyze_language_files(
        self,
        repo_path: Path,
        files: List[Dict[str, Any]],
        language: str,
        builder: GraphBuilder,
        detect_issues: bool,
        pass_number: int,
        tsconfig_map: Optional[Dict[str, Any]] = None,
        task_id: Optional[str] = None,
    ) -> None:
        """
        Analyze files of a specific language.

        Args:
            repo_path: Repository root path
            files: List of file info dicts for this language
            language: Language name
            builder: GraphBuilder for collecting results
            detect_issues: Whether to detect issues
            pass_number: Which pass we're on (1 or 2)
            tsconfig_map: Directory-to-TsConfig map for per-file tsconfig resolution
            task_id: Task UUID string for per-task isolation
        """
        logger.info(f"Analyzing {len(files)} {language} files (pass {pass_number})...")

        # Get detectors for this language
        detectors = []
        if detect_issues:
            detectors = DetectorFactory.get_detectors_for_language(language)
            logger.debug(f"Using {len(detectors)} detectors for {language}")

        # Get repository node ID for CONTAINS edges
        repo_id = sha1_text(f"REPOSITORY|{builder.repo_namespace}|{task_id}")

        # Build per-repo project structure for Java (once, not per-file)
        java_project = None
        if language == 'java':
            try:
                from ..languages.java.utils.package_resolver import JavaProjectStructure
                java_project = JavaProjectStructure(repo_path)
                logger.debug(f"Java project structure: {len(java_project.source_roots)} source roots")
            except Exception as e:
                logger.warning(f"Failed to build Java project structure: {e}")

        # Determine which languages benefit from per-file tsconfig
        ts_js_languages = {'typescript', 'javascript'}

        # Process files in parallel using thread pool
        def analyze_single_file(file_info):
            try:
                file_path = Path(file_info["absolute_path"])
                source = read_file_content(file_path)

                if source is None:
                    return None

                # Build extra kwargs for the analyzer (e.g., per-file tsconfig, java project)
                extra_kwargs = {}
                if java_project and language == 'java':
                    extra_kwargs['java_project'] = java_project
                if tsconfig_map and language in ts_js_languages:
                    nearest_tsconfig = CodeAnalyzer._find_nearest_tsconfig(
                        file_path, repo_path, tsconfig_map
                    )
                    if nearest_tsconfig:
                        extra_kwargs['tsconfig'] = nearest_tsconfig

                # Create analyzer using factory with detectors
                analyzer = AnalyzerFactory.create_for_file(
                    repo_root=repo_path,
                    file_path=file_path,
                    source=source,
                    detect_issues=detect_issues,
                    issue_detectors=detectors,
                    **extra_kwargs,
                )

                if analyzer is None:
                    return None

                # Set global symbol table for cross-file resolution
                if hasattr(analyzer, 'set_global_symbol_table'):
                    analyzer.set_global_symbol_table(builder.global_symbol_table)

                # Set global export map for barrel file resolution
                if hasattr(analyzer, 'set_global_export_map') and builder.global_export_map:
                    analyzer.set_global_export_map(builder.global_export_map)

                # Build content processor for secret redaction
                secret_findings = []
                content_processor = None

                if self._secret_scanning_enabled:
                    def content_processor(contents, source, file_path,
                                          _scanner=self._secret_scanner,
                                          _redactor=self._secret_redactor,
                                          _findings=secret_findings,
                                          _filename=file_info["path"]):
                        try:
                            findings = _scanner.scan_string(source, _filename)
                            if not findings:
                                return
                            _findings.extend(findings)
                            seen = set()
                            for f in findings:
                                if f.secret_value not in seen:
                                    seen.add(f.secret_value)
                            for content in contents:
                                content.code = _redactor.redact(content.code, findings)
                                content.docstring = _redactor.redact(content.docstring, findings)
                                content.text_for_embedding = (
                                    (content.docstring or "") + "\n" + (content.code or "")
                                ).strip()
                            logger.warning(
                                "Secrets detected in %s: %d finding(s) — values redacted",
                                _filename,
                                len(findings),
                            )
                        except Exception as e:
                            logger.error(
                                "Secret scanning/redaction failed for %s, "
                                "skipping redaction — file analysis continues: %s",
                                _filename,
                                e,
                            )

                # Run analysis
                nodes, edges, contents, vectors, issues = analyzer.analyze(
                    embedder=self._embedder,
                    content_processor=content_processor,
                )

                # Create Issue objects for any detected secrets
                if secret_findings:
                    redacted_lines = {}
                    source_lines = source.splitlines()
                    for sf in secret_findings:
                        if sf.line_number not in redacted_lines:
                            ln = sf.line_number
                            if 1 <= ln <= len(source_lines):
                                redacted_lines[ln] = self._secret_redactor.redact(
                                    source_lines[ln - 1], secret_findings
                                )
                    for sf in secret_findings:
                        issues.append(Issue(
                            severity=IssueSeverity.CRITICAL,
                            category=IssueCategory.SECRET_DETECTED,
                            message=(
                                f"Hardcoded secret detected ({sf.secret_type})"
                                f": value redacted before storage"
                            ),
                            file=file_info["path"],
                            span=Span(
                                start_line=sf.line_number,
                                start_col=0,
                                end_line=sf.line_number,
                                end_col=0,
                            ),
                            metadata={
                                "secret_type": sf.secret_type,
                                "redacted": True,
                                "code_snippet": redacted_lines.get(
                                    sf.line_number, ""
                                ),
                            },
                        ))

                # Capture export tracker for JS/TS barrel file resolution
                export_tracker_data = None
                if hasattr(analyzer, 'get_export_tracker') and hasattr(analyzer, 'get_module_path'):
                    export_tracker_data = (analyzer.get_module_path(), analyzer.get_export_tracker())

                # Create CONTAINS edge from REPOSITORY to FILE node
                for node_id, node in nodes.items():
                    if node.kind == NodeKind.FILE:
                        contains_edge = Edge(
                            src_id=repo_id,
                            dst_id=node_id,
                            edge_type=EdgeType.CONTAINS,
                            properties={}
                        )
                        edges.append(contains_edge)
                        break

                return (nodes, edges, contents, vectors, issues, export_tracker_data)
            except Exception as e:
                logger.error(f"Error analyzing {file_info.get('path', 'unknown')}: {e}")
                return None

        # Run the entire ThreadPoolExecutor operation in a separate thread
        # to avoid blocking the asyncio event loop
        def run_parallel_analysis():
            """Execute parallel file analysis in a thread pool without blocking event loop."""
            from ..utils.settings import settings
            max_workers = min(settings.thread_pool_max_workers, len(files))
            results = []
            failed_count = 0

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {executor.submit(analyze_single_file, f): f for f in files}

                for future in tqdm(
                    as_completed(futures),
                    total=len(files),
                    desc=f"Pass {pass_number}: {language}",
                    unit="file"
                ):
                    result = future.result()
                    if result:
                        results.append(result)
                    else:
                        failed_count += 1

            if failed_count:
                logger.warning(
                    f"Pass {pass_number} ({language}): {failed_count}/{len(files)} files failed analysis "
                    f"({len(files) - failed_count} succeeded)"
                )

            return results

        # Run in executor to avoid blocking the event loop
        loop = asyncio.get_running_loop()
        results = await loop.run_in_executor(None, run_parallel_analysis)

        # Add all results to graph builder (back in async context)
        for result in results:
            nodes, edges, contents, vectors, issues, export_tracker_data = result
            builder.add_analysis(nodes, edges, contents, vectors, issues)

            # Register export tracker for barrel file resolution
            if export_tracker_data:
                module_path, export_tracker = export_tracker_data
                builder.register_export_tracker(module_path, export_tracker)

    async def analyze_single_file(
        self,
        repo_path: Path,
        file_path: Path,
        builder: GraphBuilder,
        detect_issues: bool = False,
    ) -> Tuple[
        Dict[str, NodeInfo],
        List[Edge],
        List[ContentNode],
        List[VectorNode],
        List[Issue]
    ]:
        """
        Analyze a single file.
        
        Args:
            repo_path: Repository root path
            file_path: Path to the file
            builder: GraphBuilder with existing symbol table
            detect_issues: Whether to detect issues
            
        Returns:
            Tuple of (nodes, edges, contents, vectors, issues)
        """
        source = read_file_content(file_path)
        if source is None:
            return {}, [], [], [], []

        analyzer = AnalyzerFactory.create_for_file(
            repo_root=repo_path,
            file_path=file_path,
            source=source,
            detect_issues=detect_issues,
        )

        if analyzer is None:
            return {}, [], [], [], []

        if hasattr(analyzer, 'set_global_symbol_table'):
            analyzer.set_global_symbol_table(builder.global_symbol_table)

        content_processor = None

        if self._secret_scanning_enabled:
            def content_processor(contents, source_text, fpath):
                try:
                    findings = self._secret_scanner.scan_string(source_text, str(file_path))
                    if findings:
                        for content in contents:
                            content.code = self._secret_redactor.redact(content.code, findings)
                            content.docstring = self._secret_redactor.redact(content.docstring, findings)
                            content.text_for_embedding = (
                                (content.docstring or "") + "\n" + (content.code or "")
                            ).strip()
                except Exception as e:
                    logger.error(
                        "Secret scanning/redaction failed for %s, "
                        "skipping redaction — file analysis continues: %s",
                        str(file_path),
                        e,
                    )

        return analyzer.analyze(
            embedder=self._embedder,
            content_processor=content_processor,
        )

    def get_supported_languages(self) -> List[str]:
        """Get list of supported programming languages."""
        return self._registry.get_supported_languages()

    def is_file_supported(self, file_path: Path) -> bool:
        """Check if a file type is supported for analysis."""
        return AnalyzerFactory.is_file_supported(file_path)
    
    async def parse_file(
        self,
        file_path: Path,
        language: str,
        repo_namespace: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Parse a single file and return results in dict format for database persistence.
        
        Note: This is a simplified single-file parse. For proper cross-file resolution,
        use analyze_repository() with two-pass analysis.
        
        Args:
            file_path: Path to the file
            language: Programming language
            repo_namespace: Repository namespace
            
        Returns:
            Tuple of (nodes_list, edges_list, issues_list) as dictionaries
        """
        try:
            # Read file content
            source = read_file_content(file_path)
            if source is None:
                return [], [], []
            
            # Create analyzer
            analyzer = AnalyzerFactory.create_for_file(
                repo_root=file_path.parent,  # Use parent as repo root for now
                file_path=file_path,
                source=source,
                detect_issues=True,
            )
            
            if analyzer is None:
                return [], [], []
            
            # Analyze without global symbol table (single file mode)
            nodes_dict, edges_list, contents, vectors, issues_list = analyzer.analyze(
                embedder=self._embedder
            )
            
            # Convert to database format
            # Match each node with its corresponding content node for embedding text
            content_map = {c.owner_id: c for c in contents}
            vector_map = {v.owner_id: v for v in vectors}
            
            nodes_list = []
            for node_id, node_info in nodes_dict.items():
                content = content_map.get(node_id)
                vector = vector_map.get(node_id)
                
                nodes_list.append({
                    "id": node_info.id,
                    "type": node_info.kind.value,
                    "name": node_info.name,
                    "qualified_name": node_info.qname,
                    "file_path": node_info.file,
                    "start_line": node_info.span.start_line if node_info.span else None,
                    "end_line": node_info.span.end_line if node_info.span else None,
                    "code_snippet": node_info.metadata.get("code_snippet"),
                    "docstring": node_info.metadata.get("docstring"),
                    "language": language,
                    "properties": node_info.metadata,
                    "embedding": vector.embedding if vector else None,
                    "embedding_text": content.text_for_embedding if content else None,
                })
            
            edges_db = []
            for edge in edges_list:
                edges_db.append({
                    "source": edge.src_id,
                    "target": edge.dst_id,
                    "type": edge.edge_type.value,
                    "properties": edge.properties,
                })
            
            issues_db = []
            for issue in issues_list:
                issues_db.append({
                    "type": issue.category.value,
                    "severity": issue.severity.value,
                    "message": issue.message,
                    "file_path": issue.file,
                    "line_number": issue.span.start_line if issue.span else None,
                    "code_snippet": issue.metadata.get("code_snippet"),
                })
            
            return nodes_list, edges_db, issues_db
            
        except Exception as e:
            logger.error(f"Failed to parse file {file_path}: {e}", exc_info=True)
            return [], [], []
