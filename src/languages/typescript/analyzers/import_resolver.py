"""
Import resolver for TypeScript/JavaScript modules.

Handles ES6 imports, CommonJS require, TypeScript type imports, and dynamic imports.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple, TYPE_CHECKING

from ...base import BaseImportResolver

if TYPE_CHECKING:
    from ..utils import ModuleResolver
    from ....core.models import NodeInfo


class ImportKind(Enum):
    """Kind of import."""
    ES6_DEFAULT = "es6_default"
    ES6_NAMED = "es6_named"
    ES6_NAMESPACE = "es6_namespace"
    COMMONJS = "commonjs"
    DYNAMIC = "dynamic"
    TYPE_ONLY = "type_only"


@dataclass
class ImportInfo:
    """Information about a single import."""
    local_name: str                 # Name used in this file
    original_name: str              # Name in the source module
    module_specifier: str           # The import path as written
    resolved_path: Optional[str]    # Resolved absolute path (if resolvable)
    kind: ImportKind
    is_type_only: bool = False


class TypeScriptImportResolver(BaseImportResolver):
    """
    Resolves ES6, CommonJS, and TypeScript imports.

    Handles:
    - ES6 default imports: import foo from 'module'
    - ES6 named imports: import { foo } from 'module'
    - ES6 namespace imports: import * as foo from 'module'
    - CommonJS require: const foo = require('module')
    - TypeScript type imports: import type { Foo } from 'module'
    - Dynamic imports: const mod = await import('module')
    """

    def __init__(
        self,
        module_path: str,
        module_resolver: Optional['ModuleResolver'] = None
    ):
        """
        Initialize the import resolver.

        Args:
            module_path: Path of the current module
            module_resolver: Optional ModuleResolver for path resolution
        """
        super().__init__(module_path)
        self.module_resolver = module_resolver
        self.imports: Dict[str, ImportInfo] = {}
        self.type_imports: Set[str] = set()
        self.dynamic_imports: List[ImportInfo] = []

        # Global export map for barrel file resolution (set externally)
        self.global_export_map: Dict[str, Any] = {}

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
            **kwargs: Additional import details (module, is_default, etc.)
        """
        module = kwargs.get('module', '')
        is_default = kwargs.get('is_default', False)
        is_namespace = kwargs.get('is_namespace', False)
        is_type_only = kwargs.get('is_type_only', False)

        self.add_es6_import(
            local_name=alias or name,
            original_name=name,
            module_specifier=module,
            is_default=is_default,
            is_namespace=is_namespace,
            is_type_only=is_type_only,
        )

    def add_es6_import(
        self,
        local_name: str,
        original_name: str,
        module_specifier: str,
        is_default: bool = False,
        is_namespace: bool = False,
        is_type_only: bool = False
    ) -> None:
        """
        Add an ES6 import statement.

        Args:
            local_name: Name used in this file
            original_name: Name in the source module
            module_specifier: The import path as written
            is_default: Whether this is a default import
            is_namespace: Whether this is a namespace import
            is_type_only: Whether this is a type-only import
        """
        # Resolve the module path
        resolved_path = None
        if self.module_resolver:
            resolved_path = self.module_resolver.resolve(module_specifier)

        # Determine import kind
        if is_type_only:
            kind = ImportKind.TYPE_ONLY
            self.type_imports.add(local_name)
        elif is_default:
            kind = ImportKind.ES6_DEFAULT
        elif is_namespace:
            kind = ImportKind.ES6_NAMESPACE
        else:
            kind = ImportKind.ES6_NAMED

        self.imports[local_name] = ImportInfo(
            local_name=local_name,
            original_name=original_name,
            module_specifier=module_specifier,
            resolved_path=resolved_path,
            kind=kind,
            is_type_only=is_type_only,
        )

    def add_commonjs_import(
        self,
        local_name: str,
        module_specifier: str,
        destructured_name: Optional[str] = None
    ) -> None:
        """
        Add a CommonJS require statement.

        Args:
            local_name: Name used in this file
            module_specifier: The require path
            destructured_name: Name if destructured from require result
        """
        resolved_path = None
        if self.module_resolver:
            resolved_path = self.module_resolver.resolve(module_specifier)

        original_name = destructured_name or 'default'

        self.imports[local_name] = ImportInfo(
            local_name=local_name,
            original_name=original_name,
            module_specifier=module_specifier,
            resolved_path=resolved_path,
            kind=ImportKind.COMMONJS,
        )

    def add_dynamic_import(
        self,
        module_specifier: str,
        local_name: Optional[str] = None
    ) -> None:
        """
        Add a dynamic import() expression.

        Args:
            module_specifier: The import path
            local_name: Variable name if assigned
        """
        resolved_path = None
        if self.module_resolver:
            resolved_path = self.module_resolver.resolve(module_specifier)

        info = ImportInfo(
            local_name=local_name or f"__dynamic_{len(self.dynamic_imports)}",
            original_name='*',
            module_specifier=module_specifier,
            resolved_path=resolved_path,
            kind=ImportKind.DYNAMIC,
        )
        self.dynamic_imports.append(info)
        if local_name:
            self.imports[local_name] = info

    def resolve(self, identifier: str) -> Optional[str]:
        """
        Resolve an identifier to its qualified name.

        Args:
            identifier: The identifier to resolve

        Returns:
            Fully qualified name if resolved, None otherwise
        """
        if identifier in self.imports:
            info = self.imports[identifier]
            if info.resolved_path:
                if info.kind == ImportKind.ES6_DEFAULT:
                    return f"{info.resolved_path}.default"
                elif info.kind == ImportKind.ES6_NAMESPACE:
                    return info.resolved_path
                else:
                    return f"{info.resolved_path}.{info.original_name}"
            else:
                # External package - use module specifier
                return f"{info.module_specifier}.{info.original_name}"
        return None

    def resolve_with_global_context(
        self,
        identifier: str
    ) -> Optional[Tuple[str, Optional['NodeInfo']]]:
        """
        Resolve identifier using global symbol table and export map
        for cross-file resolution, including barrel file support.

        Args:
            identifier: The identifier to resolve

        Returns:
            Tuple of (qualified_name, node_info) if found, None otherwise
        """
        if identifier not in self.imports:
            return None

        info = self.imports[identifier]
        if not info.resolved_path:
            # External package - return as external reference
            qname = f"{info.module_specifier}.{info.original_name}"
            return (qname, None)

        # Look up in global symbol table
        if self.global_symbol_table:
            # Try direct lookup
            if info.kind == ImportKind.ES6_DEFAULT:
                qname = f"{info.resolved_path}.default"
            else:
                qname = f"{info.resolved_path}.{info.original_name}"
            if qname in self.global_symbol_table:
                return (qname, self.global_symbol_table[qname])

        # Try barrel file resolution via global export map
        if self.global_export_map and info.resolved_path:
            result = self._resolve_through_export_map(info)
            if result:
                return result

        return (f"{info.resolved_path}.{info.original_name}", None)

    def _resolve_through_export_map(
        self,
        info: ImportInfo
    ) -> Optional[Tuple[str, Optional['NodeInfo']]]:
        """
        Resolve an import through the global export map (barrel file resolution).

        Args:
            info: ImportInfo for the import to resolve

        Returns:
            Tuple of (qualified_name, node_info) if resolved, None otherwise
        """
        # Find the export tracker for the resolved module path
        tracker = self.global_export_map.get(info.resolved_path)

        # Also try with /index suffix (barrel file pattern)
        if not tracker:
            import posixpath
            index_path = posixpath.join(info.resolved_path, "index")
            tracker = self.global_export_map.get(index_path)

        if not tracker:
            return None

        # Look up the export
        if info.kind == ImportKind.ES6_DEFAULT:
            export_info = tracker.get_export('default')
        else:
            export_info = tracker.get_export(info.original_name)

        if export_info and export_info.node_info:
            return (export_info.node_info.qname, export_info.node_info)

        return None

    def get_all_imports(self) -> List[str]:
        """
        Get all imported modules/packages.

        Returns:
            List of imported module specifiers
        """
        return list(set(info.module_specifier for info in self.imports.values()))

    def is_type_only_import(self, identifier: str) -> bool:
        """
        Check if an import is type-only.

        Args:
            identifier: The identifier to check

        Returns:
            True if the import is type-only
        """
        return identifier in self.type_imports

    def get_import_info(self, identifier: str) -> Optional[ImportInfo]:
        """
        Get import info for an identifier.

        Args:
            identifier: The identifier to look up

        Returns:
            ImportInfo if found, None otherwise
        """
        return self.imports.get(identifier)
