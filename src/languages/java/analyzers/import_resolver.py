"""
Import resolver for Java analyzer.

Handles resolution of Java import statements including single-type imports,
wildcard imports, static imports, and java.lang auto-imports.
"""

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Set

from ...base import BaseImportResolver
from ..utils.java_lang_types import JAVA_LANG_TYPES

logger = logging.getLogger(__name__)


class ImportKind(Enum):
    SINGLE_TYPE = "single_type"         # import com.example.Foo
    WILDCARD = "wildcard"               # import com.example.*
    STATIC_SINGLE = "static_single"     # import static com.example.Foo.BAR
    STATIC_WILDCARD = "static_wildcard" # import static com.example.Foo.*


@dataclass
class ImportInfo:
    """Information about a single import."""
    full_path: str          # Full import path as written
    simple_name: str        # Simple name (last segment)
    package: str            # Package part (everything before simple name)
    kind: ImportKind
    is_static: bool = False


class JavaImportResolver(BaseImportResolver):
    """
    Resolves Java imports to fully qualified class/method names.

    Handles:
    - Single-type imports: import com.example.Foo -> Foo resolves to com.example.Foo
    - Wildcard imports: import com.example.* -> unresolved names try com.example.<name>
    - Static imports: import static com.example.Foo.bar -> bar resolves to com.example.Foo.bar
    - java.lang auto-import: String, Object, Integer, etc. always resolve
    - Same-package resolution: classes in same package resolve without import
    """

    def __init__(self, package_name: str):
        """
        Initialize the import resolver.

        Args:
            package_name: The package of the current file
        """
        super().__init__(package_name)
        self.package_name = package_name
        self.single_imports: Dict[str, ImportInfo] = {}     # simple_name -> ImportInfo
        self.wildcard_imports: List[ImportInfo] = []
        self.static_imports: Dict[str, ImportInfo] = {}     # simple_name -> ImportInfo
        self.static_wildcard_imports: List[ImportInfo] = []
        # Reverse index for efficient suffix matching (populated lazily)
        self._simple_name_index: Optional[Dict[str, List[str]]] = None

    def set_package(self, package_name: str):
        """Set the package name (called when visiting package declaration)."""
        self.package_name = package_name
        self.module_name = package_name

    def add_single_import(self, full_path: str, is_static: bool = False):
        """Add a single-type or single-static import."""
        parts = full_path.rsplit('.', 1)
        simple_name = parts[-1] if len(parts) > 1 else full_path
        package = parts[0] if len(parts) > 1 else ''

        info = ImportInfo(
            full_path=full_path,
            simple_name=simple_name,
            package=package,
            kind=ImportKind.STATIC_SINGLE if is_static else ImportKind.SINGLE_TYPE,
            is_static=is_static,
        )

        if is_static:
            self.static_imports[simple_name] = info
        else:
            self.single_imports[simple_name] = info

    def add_wildcard_import(self, package_path: str, is_static: bool = False):
        """Add a wildcard import (com.example.*)."""
        info = ImportInfo(
            full_path=f"{package_path}.*",
            simple_name='*',
            package=package_path,
            kind=ImportKind.STATIC_WILDCARD if is_static else ImportKind.WILDCARD,
            is_static=is_static,
        )

        if is_static:
            self.static_wildcard_imports.append(info)
        else:
            self.wildcard_imports.append(info)

    def add_import(self, name: str, alias: Optional[str] = None, **kwargs):
        """BaseImportResolver interface."""
        is_static = kwargs.get('is_static', False)
        if name.endswith('.*'):
            self.add_wildcard_import(name[:-2], is_static=is_static)
        else:
            self.add_single_import(name, is_static=is_static)

    def resolve(self, identifier: str) -> Optional[str]:
        """
        Resolve a simple name to its fully qualified name.

        Resolution order (matches JLS precedence):
        1. Single-type imports (exact match, highest priority per JLS 7.5.1)
        2. Same-package classes (implicit import per JLS 7.5.5)
        3. java.lang types (always auto-imported per JLS 7.5.5)
        4. Wildcard imports (check against global symbol table per JLS 7.5.2)
        5. Static imports — single and wildcard (per JLS 7.5.3, 7.5.4)
        6. Global symbol table suffix match (best-effort fallback)

        Args:
            identifier: The simple name to resolve

        Returns:
            Fully qualified name if resolved, None otherwise
        """
        # Handle dotted identifiers (e.g., Outer.Inner, com.example.Foo)
        if '.' in identifier:
            return self._resolve_dotted(identifier)

        # 1. Single-type import
        if identifier in self.single_imports:
            return self.single_imports[identifier].full_path

        # 2. Same-package class
        if self.package_name:
            same_package_qname = f"{self.package_name}.{identifier}"
            if self.global_symbol_table and same_package_qname in self.global_symbol_table:
                return same_package_qname

        # 3. java.lang types
        if identifier in JAVA_LANG_TYPES:
            return f"java.lang.{identifier}"

        # 4. Wildcard imports — check against global symbol table first,
        #    then accept the candidate as-is for external types
        for wildcard in self.wildcard_imports:
            candidate = f"{wildcard.package}.{identifier}"
            if self.global_symbol_table and candidate in self.global_symbol_table:
                return candidate

        # If no match in symbol table, resolve via wildcard heuristic for type names.
        # With one wildcard: resolve directly.
        # With multiple wildcards: try each, pick the first (best-effort).
        if self.wildcard_imports and identifier and identifier[0].isupper():
            if len(self.wildcard_imports) == 1:
                return f"{self.wildcard_imports[0].package}.{identifier}"
            else:
                # Multiple wildcards — pick the first as best-effort.
                # The Java compiler would error on ambiguity, but the indexer
                # should still create a reasonable edge.
                logger.debug(
                    f"Ambiguous wildcard resolution for '{identifier}' across "
                    f"{len(self.wildcard_imports)} wildcard imports; using first match"
                )
                return f"{self.wildcard_imports[0].package}.{identifier}"

        # 5. Static imports
        if identifier in self.static_imports:
            return self.static_imports[identifier].full_path
        for static_wildcard in self.static_wildcard_imports:
            candidate = f"{static_wildcard.package}.{identifier}"
            if self.global_symbol_table and candidate in self.global_symbol_table:
                return candidate

        # 6. Global symbol table suffix match (best-effort fallback)
        # Uses a reverse index for O(1) lookup instead of O(n) iteration.
        match = self._suffix_match(identifier)
        if match:
            return match

        return None

    def _resolve_dotted(self, identifier: str) -> str:
        """
        Resolve a dotted identifier like 'Outer.Inner' or 'Foo.CONSTANT'.

        Instead of returning as-is, tries to resolve the first part
        and re-qualify the rest.
        """
        # Check if the full dotted name exists in symbol tables
        if self.global_symbol_table and identifier in self.global_symbol_table:
            return identifier

        # Try resolving the first part (e.g., 'Outer' from 'Outer.Inner')
        first_dot = identifier.index('.')
        first_part = identifier[:first_dot]
        rest = identifier[first_dot:]  # includes the leading dot

        # Check single-type imports for the first part
        if first_part in self.single_imports:
            return self.single_imports[first_part].full_path + rest

        # Check same-package
        if self.package_name:
            same_pkg = f"{self.package_name}.{first_part}"
            if self.global_symbol_table and same_pkg in self.global_symbol_table:
                return same_pkg + rest

        # Check java.lang
        if first_part in JAVA_LANG_TYPES:
            return f"java.lang.{first_part}" + rest

        # Suffix match for the first part
        match = self._suffix_match(first_part)
        if match:
            return match + rest

        # Cannot resolve — return as-is
        return identifier

    def _build_simple_name_index(self):
        """Build a reverse index: simple_name -> [qualified_name, ...] for O(1) lookup."""
        self._simple_name_index = {}
        if not self.global_symbol_table:
            return
        for qname in self.global_symbol_table:
            dot_idx = qname.rfind('.')
            simple = qname[dot_idx + 1:] if dot_idx >= 0 else qname
            if simple not in self._simple_name_index:
                self._simple_name_index[simple] = []
            self._simple_name_index[simple].append(qname)

    def _suffix_match(self, identifier: str) -> Optional[str]:
        """
        Find a unique match for identifier in the global symbol table
        using a reverse index for O(1) lookup.
        """
        if not self.global_symbol_table:
            return None

        # Build index lazily on first use
        if self._simple_name_index is None:
            self._build_simple_name_index()

        matches = self._simple_name_index.get(identifier)
        if not matches:
            return None
        if len(matches) == 1:
            return matches[0]
        # Multiple matches = ambiguous; don't guess
        return None

    def get_all_imports(self) -> List[str]:
        """Get all import paths."""
        imports = [info.full_path for info in self.single_imports.values()]
        imports.extend(info.full_path for info in self.wildcard_imports)
        imports.extend(info.full_path for info in self.static_imports.values())
        imports.extend(info.full_path for info in self.static_wildcard_imports)
        return imports
