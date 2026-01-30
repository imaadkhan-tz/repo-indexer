"""
Package.json reader.

Parses package.json files to extract dependency information and module metadata.
"""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Set

logger = logging.getLogger(__name__)


@dataclass
class PackageJson:
    """Parsed package.json data."""

    name: Optional[str] = None
    version: Optional[str] = None
    main: Optional[str] = None
    module: Optional[str] = None
    types: Optional[str] = None
    exports: Dict[str, Any] = field(default_factory=dict)
    imports: Dict[str, Any] = field(default_factory=dict)
    dependencies: Dict[str, str] = field(default_factory=dict)
    dev_dependencies: Dict[str, str] = field(default_factory=dict)
    peer_dependencies: Dict[str, str] = field(default_factory=dict)
    workspaces: list = field(default_factory=list)

    def get_all_dependencies(self) -> Set[str]:
        """
        Get all dependency package names.

        Returns:
            Set of all dependency package names
        """
        return (
            set(self.dependencies.keys()) |
            set(self.dev_dependencies.keys()) |
            set(self.peer_dependencies.keys())
        )

    def is_dependency(self, package_name: str) -> bool:
        """
        Check if a package is a dependency.

        Args:
            package_name: Name of the package to check

        Returns:
            True if the package is a dependency
        """
        return package_name in self.get_all_dependencies()

    def is_production_dependency(self, package_name: str) -> bool:
        """
        Check if a package is a production dependency.

        Args:
            package_name: Name of the package to check

        Returns:
            True if the package is a production dependency
        """
        return package_name in self.dependencies

    def is_dev_dependency(self, package_name: str) -> bool:
        """
        Check if a package is a dev dependency.

        Args:
            package_name: Name of the package to check

        Returns:
            True if the package is a dev dependency
        """
        return package_name in self.dev_dependencies


class PackageReader:
    """
    Reads and parses package.json files.

    Handles:
    - Standard package.json fields
    - Workspaces for monorepos
    - Module exports configuration
    """

    @classmethod
    def find_and_parse(cls, repo_root: Path) -> Optional[PackageJson]:
        """
        Find and parse package.json in the repository.

        Args:
            repo_root: Root directory of the repository

        Returns:
            Parsed PackageJson or None if not found
        """
        package_path = repo_root / 'package.json'
        if package_path.exists():
            try:
                return cls.parse(package_path)
            except Exception as e:
                logger.warning(f"Failed to parse {package_path}: {e}")
                return None
        return None

    @classmethod
    def parse(cls, package_path: Path) -> PackageJson:
        """
        Parse a package.json file.

        Args:
            package_path: Path to the package.json file

        Returns:
            Parsed PackageJson object
        """
        with open(package_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        # Handle workspaces (can be list or object with packages key)
        workspaces = data.get('workspaces', [])
        if isinstance(workspaces, dict):
            workspaces = workspaces.get('packages', [])

        return PackageJson(
            name=data.get('name'),
            version=data.get('version'),
            main=data.get('main'),
            module=data.get('module'),
            types=data.get('types') or data.get('typings'),
            exports=data.get('exports', {}),
            imports=data.get('imports', {}),
            dependencies=data.get('dependencies', {}),
            dev_dependencies=data.get('devDependencies', {}),
            peer_dependencies=data.get('peerDependencies', {}),
            workspaces=workspaces,
        )

    @classmethod
    def get_entry_point(
        cls,
        package_json: PackageJson,
        prefer_esm: bool = True
    ) -> Optional[str]:
        """
        Get the main entry point for a package.

        Args:
            package_json: Parsed package.json data
            prefer_esm: Whether to prefer ESM module over CommonJS

        Returns:
            Entry point path or None
        """
        if prefer_esm and package_json.module:
            return package_json.module
        return package_json.main

    @classmethod
    def resolve_export(
        cls,
        package_json: PackageJson,
        subpath: str = '.',
        conditions: Optional[list] = None
    ) -> Optional[str]:
        """
        Resolve a package export using the exports field.

        Implements basic package.json exports resolution.

        Args:
            package_json: Parsed package.json data
            subpath: The export subpath (e.g., '.', './utils')
            conditions: Export conditions to check (e.g., ['import', 'require'])

        Returns:
            Resolved export path or None
        """
        if not package_json.exports:
            return None

        conditions = conditions or ['import', 'default']
        exports = package_json.exports

        # Handle simple string export
        if isinstance(exports, str):
            return exports if subpath == '.' else None

        # Handle exports object
        if isinstance(exports, dict):
            # Check for subpath
            export_value = exports.get(subpath)

            if export_value is None and subpath != '.':
                return None

            if export_value is None:
                # No explicit '.' entry, check for conditional exports at root
                export_value = exports

            # Resolve conditional exports
            if isinstance(export_value, str):
                return export_value

            if isinstance(export_value, dict):
                for condition in conditions:
                    if condition in export_value:
                        result = export_value[condition]
                        if isinstance(result, str):
                            return result
                        # Could be nested conditions, recurse
                        if isinstance(result, dict):
                            return cls._resolve_conditions(result, conditions)

        return None

    @classmethod
    def _resolve_conditions(
        cls,
        export_value: Dict[str, Any],
        conditions: list
    ) -> Optional[str]:
        """
        Recursively resolve conditional exports.

        Args:
            export_value: Export value dictionary
            conditions: Export conditions to check

        Returns:
            Resolved export path or None
        """
        for condition in conditions:
            if condition in export_value:
                result = export_value[condition]
                if isinstance(result, str):
                    return result
                if isinstance(result, dict):
                    return cls._resolve_conditions(result, conditions)

        # Check for 'default' condition
        if 'default' in export_value:
            result = export_value['default']
            if isinstance(result, str):
                return result

        return None
