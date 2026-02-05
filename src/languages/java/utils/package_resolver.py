"""
Java package-to-path resolution utilities.

Resolves Java packages to filesystem paths and vice versa,
handling Maven/Gradle conventions and multi-module projects.
"""

import itertools
import logging
import os
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# Directories to skip when scanning for source roots
_SKIP_DIRECTORIES = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__",
    "target", "build", "out", "bin", ".gradle", ".mvn",
    ".idea", ".vscode", "generated-sources", "generated-test-sources",
    "apt_generated", "generated",
}

# Standard source root directories (relative to a module root)
_SOURCE_ROOT_CANDIDATES = [
    'src/main/java',
    'src/test/java',
    'src/main/kotlin',
    'src/test/kotlin',
    'src/main/groovy',
    'src/test/groovy',
    # Android source sets
    'src/debug/java',
    'src/release/java',
    'src/androidTest/java',
    # Less common
    'src',
    'source',
    'java',
]


class JavaProjectStructure:
    """
    Computed once per repository. Detects source roots, modules, and build configuration.

    Passed to each JavaAnalyzer instance via extra_kwargs (same pattern as tsconfig for TS).
    """

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root

        # Parse build config to supplement convention-based detection
        self._build_config = None
        try:
            from .build_config_reader import BuildConfigReader
            self._build_config = BuildConfigReader.find_and_parse(repo_root)
        except Exception as e:
            logger.debug(f"Build config parsing skipped: {e}")

        self.module_roots = self._find_all_module_roots()
        self.source_roots = self._detect_all_source_roots()

    def _find_all_module_roots(self) -> List[Path]:
        """Recursively find all module root directories."""
        modules = [self.repo_root]

        # Add modules from build config if available
        if self._build_config and self._build_config.modules:
            for mod_path in self._build_config.modules:
                mod_dir = self.repo_root / mod_path
                if mod_dir.is_dir() and mod_dir not in modules:
                    modules.append(mod_dir)

        # Also scan for build files to discover modules not listed in settings
        build_files = ['pom.xml', 'build.gradle', 'build.gradle.kts']
        for build_file_name in build_files:
            for build_file in self.repo_root.rglob(build_file_name):
                if any(skip in build_file.parts for skip in _SKIP_DIRECTORIES):
                    continue
                module_dir = build_file.parent
                if module_dir != self.repo_root and module_dir not in modules:
                    modules.append(module_dir)

        return modules

    def _detect_all_source_roots(self) -> List[Path]:
        """Detect source roots across all modules."""
        roots = []

        # Use build config source directories if available
        if self._build_config:
            all_dirs = (self._build_config.source_directories +
                        self._build_config.test_directories)
            for module_root in self.module_roots:
                for src_dir in all_dirs:
                    path = module_root / src_dir
                    if path.is_dir() and path not in roots:
                        roots.append(path)

        # Also check conventional source root candidates
        for module_root in self.module_roots:
            for candidate in _SOURCE_ROOT_CANDIDATES:
                path = module_root / candidate
                if path.is_dir() and path not in roots:
                    roots.append(path)

        # If no conventional source roots found, try package-declaration inference
        if not roots:
            roots = self._infer_source_roots_from_packages()

        # Final fallback
        if not roots:
            roots = [self.repo_root]

        return roots

    def _infer_source_roots_from_packages(self) -> List[Path]:
        """
        Sample .java files, parse their package declarations,
        and infer source roots by walking up the directory tree.

        Samples up to 50 files, reads up to 30 lines per file,
        and spreads samples across different top-level directories
        for better coverage in multi-module projects.
        """
        inferred = set()
        max_samples = 50

        # Collect all candidate files first, then spread across directories
        candidates = []
        for java_file in self.repo_root.rglob('*.java'):
            if any(skip in java_file.parts for skip in _SKIP_DIRECTORIES):
                continue
            candidates.append(java_file)
            # Cap collection to avoid scanning massive repos entirely
            if len(candidates) >= max_samples * 5:
                break

        # Spread samples across top-level directories for better coverage
        if len(candidates) > max_samples:
            by_dir: dict = {}
            for f in candidates:
                try:
                    rel = f.relative_to(self.repo_root)
                    top = rel.parts[0] if len(rel.parts) > 1 else ''
                except ValueError:
                    top = ''
                by_dir.setdefault(top, []).append(f)

            # Round-robin across directories
            selected = []
            dirs = list(by_dir.values())
            idx = 0
            while len(selected) < max_samples and dirs:
                bucket = dirs[idx % len(dirs)]
                if bucket:
                    selected.append(bucket.pop(0))
                else:
                    dirs.pop(idx % len(dirs))
                    if not dirs:
                        break
                    continue
                idx += 1
            candidates = selected

        for java_file in candidates[:max_samples]:
            try:
                with open(java_file, 'r', encoding='utf-8-sig', errors='ignore') as f:
                    for line in itertools.islice(f, 30):
                        line = line.strip()
                        # Strip inline comments before checking
                        comment_idx = line.find('//')
                        if comment_idx > 0:
                            line = line[:comment_idx].strip()
                        if line.startswith('package ') and line.endswith(';'):
                            package = line[8:-1].strip()
                            package_path = package.replace('.', os.sep)
                            file_dir = str(java_file.parent)
                            if file_dir.endswith(package_path):
                                source_root = file_dir[:-len(package_path)].rstrip(os.sep)
                                if source_root:
                                    inferred.add(Path(source_root))
                            break
            except Exception:
                continue

        return list(inferred)

    def get_source_root_for_file(self, file_path: Path) -> Path:
        """Find the source root that contains this file."""
        for source_root in self.source_roots:
            try:
                file_path.relative_to(source_root)
                return source_root
            except ValueError:
                continue
        return self.repo_root

    def derive_package_for_file(self, file_path: Path) -> str:
        """Derive package name from file path relative to its source root."""
        source_root = self.get_source_root_for_file(file_path)
        try:
            relative = file_path.parent.relative_to(source_root)
            package = str(relative).replace('/', '.').replace('\\', '.')
            return package if package != '.' else ''
        except ValueError:
            return ''
