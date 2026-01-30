"""
Export tracker for TypeScript/JavaScript modules.

Tracks all exports from a module for cross-file resolution and barrel file support.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ExportKind(Enum):
    """Kind of export."""
    NAMED = "named"
    DEFAULT = "default"
    REEXPORT = "reexport"
    REEXPORT_ALL = "reexport_all"


@dataclass
class ExportInfo:
    """Information about a single export."""
    exported_name: str              # Name as seen by importers
    local_name: Optional[str]       # Local name in this module (for re-exports)
    kind: ExportKind
    source_module: Optional[str]    # For re-exports: the source module path
    node_info: Optional[Any]        # Reference to the NodeInfo if available
    is_type_only: bool = False      # TypeScript type-only export


@dataclass
class ExportTracker:
    """
    Tracks all exports from a module for cross-file resolution.

    This is used to resolve imports through barrel files (index.ts files
    that re-export from other modules).
    """

    module_path: str
    exports: Dict[str, ExportInfo] = field(default_factory=dict)
    reexport_all_sources: List[str] = field(default_factory=list)
    has_default_export: bool = False

    def add_export(
        self,
        name: str,
        node_info: Any,
        is_default: bool = False,
        local_name: Optional[str] = None,
        is_type_only: bool = False
    ) -> None:
        """
        Add a direct export from this module.

        Args:
            name: Exported name
            node_info: NodeInfo for the exported entity
            is_default: Whether this is a default export
            local_name: Local name if different from exported name
            is_type_only: Whether this is a type-only export
        """
        kind = ExportKind.DEFAULT if is_default else ExportKind.NAMED
        self.exports[name] = ExportInfo(
            exported_name=name,
            local_name=local_name or name,
            kind=kind,
            source_module=None,
            node_info=node_info,
            is_type_only=is_type_only,
        )
        if is_default:
            self.has_default_export = True

    def add_reexport(
        self,
        exported_name: str,
        source_module: str,
        local_name: Optional[str] = None,
        is_type_only: bool = False
    ) -> None:
        """
        Add a re-export: export { foo } from './module'

        Args:
            exported_name: Name as exported
            source_module: Source module path
            local_name: Name in source module
            is_type_only: Whether this is a type-only export
        """
        self.exports[exported_name] = ExportInfo(
            exported_name=exported_name,
            local_name=local_name or exported_name,
            kind=ExportKind.REEXPORT,
            source_module=source_module,
            node_info=None,
            is_type_only=is_type_only,
        )

    def add_reexport_all(self, source_module: str) -> None:
        """
        Add a namespace re-export: export * from './module'

        Args:
            source_module: Source module path
        """
        self.reexport_all_sources.append(source_module)

    def get_export(self, name: str) -> Optional[ExportInfo]:
        """
        Get export info by name.

        Args:
            name: Export name to look up

        Returns:
            ExportInfo if found, None otherwise
        """
        return self.exports.get(name)

    def get_all_exports(self) -> Dict[str, ExportInfo]:
        """
        Get all exports including resolved re-exports.

        Returns:
            Dictionary of all exports
        """
        return self.exports.copy()

    def has_export(self, name: str) -> bool:
        """
        Check if this module exports the given name.

        Args:
            name: Export name to check

        Returns:
            True if the name is exported
        """
        return name in self.exports
