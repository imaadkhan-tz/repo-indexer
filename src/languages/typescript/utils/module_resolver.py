"""
JavaScript/TypeScript module resolver.

Resolves module specifiers to file paths, handling:
- Relative imports (./foo, ../bar)
- Path aliases from tsconfig.json (@/components, @utils)
- Index file resolution (./folder -> ./folder/index.ts)
- Package imports (marks as external)
"""

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from .tsconfig_reader import TsConfig
    from .package_reader import PackageJson

logger = logging.getLogger(__name__)


class ModuleResolver:
    """
    Resolves JavaScript/TypeScript module specifiers to file paths.

    This resolver handles the complex module resolution algorithm used
    by TypeScript and JavaScript bundlers.
    """

    # File extensions to try when resolving (in priority order)
    EXTENSIONS = ['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.json']

    # JS-to-TS extension remapping for modern moduleResolution (node16/nodenext)
    JS_TO_TS_EXTENSIONS = {
        '.js': '.ts',
        '.jsx': '.tsx',
        '.mjs': '.mts',
        '.cjs': '.cts',
    }

    # Index files to check when resolving directories
    INDEX_FILES = ['index.ts', 'index.tsx', 'index.js', 'index.jsx', 'index.mjs']

    def __init__(
        self,
        repo_root: Path,
        current_file: Path,
        tsconfig: Optional['TsConfig'] = None,
        package_json: Optional['PackageJson'] = None
    ):
        """
        Initialize the module resolver.

        Args:
            repo_root: Root directory of the repository
            current_file: Path to the file being analyzed
            tsconfig: Parsed tsconfig.json data
            package_json: Parsed package.json data
        """
        self.repo_root = repo_root.resolve()
        self.current_file = current_file
        self.current_dir = current_file.parent
        self.tsconfig = tsconfig
        self.package_json = package_json

        # Build path alias map from tsconfig
        self.path_aliases: Dict[str, List[str]] = {}
        if tsconfig and tsconfig.paths:
            self._build_path_aliases(tsconfig)

    def _build_path_aliases(self, tsconfig: 'TsConfig') -> None:
        """
        Build path alias map from tsconfig.json paths.

        Args:
            tsconfig: Parsed tsconfig configuration
        """
        base_url = tsconfig.base_url or self.repo_root

        for alias, targets in tsconfig.paths.items():
            # Remove trailing /* for matching
            alias_prefix = alias.rstrip('*').rstrip('/')

            resolved_targets = []
            for target in targets:
                # Resolve relative to baseUrl
                target_path = target.rstrip('*').rstrip('/')
                resolved = base_url / target_path
                resolved_targets.append(str(resolved))

            self.path_aliases[alias_prefix] = resolved_targets

    def resolve(self, module_specifier: str) -> Optional[str]:
        """
        Resolve a module specifier to an absolute file path.

        Args:
            module_specifier: The import path (e.g., './utils', '@/components')

        Returns:
            Module path (relative to repo root) if resolvable, None for external packages
        """
        # 1. Check for relative imports
        if module_specifier.startswith('.'):
            return self._resolve_relative(module_specifier)

        # 2. Check package.json imports field (#subpath imports)
        if module_specifier.startswith('#'):
            pkg_imports_result = self._resolve_package_imports(module_specifier)
            if pkg_imports_result:
                return pkg_imports_result

        # 3. Check path aliases (tsconfig paths)
        alias_result = self._resolve_alias(module_specifier)
        if alias_result:
            return alias_result

        # 4. Check baseUrl-only resolution (e.g., "components/Foo" -> "<baseUrl>/components/Foo")
        base_url_result = self._resolve_base_url(module_specifier)
        if base_url_result:
            return base_url_result

        # 5. Package import (external) - return None
        # These are dependencies from node_modules
        return None

    def _resolve_relative(self, specifier: str) -> Optional[str]:
        """
        Resolve a relative import.

        Args:
            specifier: Relative import specifier (starts with ./ or ../)

        Returns:
            Resolved module path or None
        """
        # Calculate target path
        target = (self.current_dir / specifier).resolve()

        # Try exact match with extensions
        resolved = self._try_resolve_file(target)
        if resolved:
            return self._to_module_path(resolved)

        # Try as directory with index file
        resolved = self._try_resolve_directory(target)
        if resolved:
            return self._to_module_path(resolved)

        return None

    def _resolve_alias(self, specifier: str) -> Optional[str]:
        """
        Resolve a path alias from tsconfig.

        Args:
            specifier: Module specifier that might match an alias

        Returns:
            Resolved module path or None
        """
        # Sort aliases by length (longest first) for correct matching
        sorted_aliases = sorted(
            self.path_aliases.keys(),
            key=len,
            reverse=True
        )

        for alias_prefix in sorted_aliases:
            if specifier == alias_prefix or specifier.startswith(alias_prefix + '/'):
                # Calculate the rest of the path after alias
                if specifier == alias_prefix:
                    rest = ''
                else:
                    rest = specifier[len(alias_prefix):].lstrip('/')

                # Try each target
                for target_base in self.path_aliases[alias_prefix]:
                    if rest:
                        target = Path(target_base) / rest
                    else:
                        target = Path(target_base)

                    # Try exact match with extensions
                    resolved = self._try_resolve_file(target)
                    if resolved:
                        return self._to_module_path(resolved)

                    # Try as directory with index file
                    resolved = self._try_resolve_directory(target)
                    if resolved:
                        return self._to_module_path(resolved)

        return None

    def _resolve_package_imports(self, specifier: str) -> Optional[str]:
        """
        Resolve a #subpath import from package.json imports field.

        Handles patterns like:
            "#utils": "./src/utils/index.js"
            "#components/*": "./src/components/*"

        Args:
            specifier: Import specifier starting with #

        Returns:
            Resolved module path or None
        """
        if not self.package_json or not self.package_json.imports:
            return None

        for pattern, target in self.package_json.imports.items():
            # Resolve conditional exports to a string target
            resolved_target = self._resolve_import_target(target)
            if resolved_target is None:
                continue

            if pattern == specifier:
                # Exact match: "#utils" -> "./src/utils/index.js"
                target_path = (self.repo_root / resolved_target).resolve()
                resolved = self._try_resolve_file(target_path)
                if resolved:
                    return self._to_module_path(resolved)
                resolved = self._try_resolve_directory(target_path)
                if resolved:
                    return self._to_module_path(resolved)

            elif pattern.endswith('/*'):
                # Wildcard match: "#components/*" -> "./src/components/*"
                prefix = pattern[:-1]  # "#components/"
                if specifier.startswith(prefix):
                    rest = specifier[len(prefix):]
                    resolved_target_base = resolved_target[:-1]  # "./src/components/"
                    target_path = (self.repo_root / (resolved_target_base + rest)).resolve()
                    resolved = self._try_resolve_file(target_path)
                    if resolved:
                        return self._to_module_path(resolved)
                    resolved = self._try_resolve_directory(target_path)
                    if resolved:
                        return self._to_module_path(resolved)

        return None

    @staticmethod
    def _resolve_import_target(target: Any) -> Optional[str]:
        """
        Resolve a package.json imports target value to a string path.

        Handles string values and conditional export objects.

        Args:
            target: The target value (string or dict with conditions)

        Returns:
            Resolved path string or None
        """
        if isinstance(target, str):
            return target
        if isinstance(target, dict):
            # Try common conditions in priority order
            for condition in ('import', 'default', 'require'):
                if condition in target:
                    val = target[condition]
                    if isinstance(val, str):
                        return val
        return None

    def _resolve_base_url(self, specifier: str) -> Optional[str]:
        """
        Resolve a module specifier relative to tsconfig baseUrl.

        This handles the common pattern where tsconfig has "baseUrl": "src"
        and imports like "components/Foo" resolve to "src/components/Foo".

        Args:
            specifier: Non-relative module specifier

        Returns:
            Resolved module path or None
        """
        if not self.tsconfig or not self.tsconfig.base_url:
            return None

        target = self.tsconfig.base_url / specifier

        # Try exact match with extensions
        resolved = self._try_resolve_file(target)
        if resolved:
            return self._to_module_path(resolved)

        # Try as directory with index file
        resolved = self._try_resolve_directory(target)
        if resolved:
            return self._to_module_path(resolved)

        return None

    def _try_resolve_file(self, path: Path) -> Optional[Path]:
        """
        Try to resolve a file path, trying extensions if needed.

        Args:
            path: Path to resolve

        Returns:
            Resolved file path or None
        """
        # If path already has a known extension and exists
        if path.suffix in self.EXTENSIONS and path.exists():
            return path

        # If path has a JS extension but doesn't exist, try the TS counterpart
        # This handles modern moduleResolution (node16/nodenext) where imports
        # use .js extensions but source files are .ts
        if path.suffix in self.JS_TO_TS_EXTENSIONS and not path.exists():
            ts_ext = self.JS_TO_TS_EXTENSIONS[path.suffix]
            ts_candidate = path.with_suffix(ts_ext)
            if ts_candidate.exists():
                return ts_candidate

        # Try each extension
        for ext in self.EXTENSIONS:
            # Try path.ext (e.g., ./foo -> ./foo.ts)
            candidate = Path(str(path) + ext)
            if candidate.exists():
                return candidate

            # Also try replacing extension if one exists
            if path.suffix:
                candidate = path.with_suffix(ext)
                if candidate.exists():
                    return candidate

        # Check if original path exists (for json imports etc.)
        if path.exists() and path.is_file():
            return path

        return None

    def _try_resolve_directory(self, path: Path) -> Optional[Path]:
        """
        Try to resolve a directory import via index file.

        Args:
            path: Directory path to resolve

        Returns:
            Resolved index file path or None
        """
        if not path.exists() or not path.is_dir():
            return None

        for index_file in self.INDEX_FILES:
            candidate = path / index_file
            if candidate.exists():
                return candidate

        return None

    def _to_module_path(self, file_path: Path) -> str:
        """
        Convert a file path to a module path (relative to repo root).

        Args:
            file_path: Absolute file path

        Returns:
            Module path string
        """
        try:
            relative = file_path.resolve().relative_to(self.repo_root)
            # Remove extension for module path
            module_path = str(relative.with_suffix(''))
            # Use forward slashes for consistency
            return module_path.replace('\\', '/')
        except ValueError:
            # Path is outside repo root, return as-is
            return str(file_path)

    def is_external_package(self, module_specifier: str) -> bool:
        """
        Check if a module specifier refers to an external package.

        Args:
            module_specifier: The import path

        Returns:
            True if this is an external package (from node_modules)
        """
        # Relative imports are not external
        if module_specifier.startswith('.'):
            return False

        # #subpath imports are not external
        if module_specifier.startswith('#'):
            return False

        # Check if it matches any path alias
        for alias_prefix in self.path_aliases:
            if module_specifier == alias_prefix or module_specifier.startswith(alias_prefix + '/'):
                return False

        # Check if it resolves via baseUrl
        if self._resolve_base_url(module_specifier) is not None:
            return False

        # Everything else is external
        return True

    def get_package_name(self, module_specifier: str) -> Optional[str]:
        """
        Extract the package name from a module specifier.

        Handles scoped packages (@org/package) and subpath imports.

        Args:
            module_specifier: The import path

        Returns:
            Package name or None if not an external package
        """
        if not self.is_external_package(module_specifier):
            return None

        parts = module_specifier.split('/')

        # Handle scoped packages (@org/package)
        if parts[0].startswith('@') and len(parts) >= 2:
            return f"{parts[0]}/{parts[1]}"

        # Regular package
        return parts[0]
