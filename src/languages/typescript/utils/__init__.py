"""
Utility modules for TypeScript/JavaScript language support.

This package contains utilities for:
- Parsing tsconfig.json and jsconfig.json files
- Parsing package.json files
- Resolving module specifiers to file paths
"""

from .tsconfig_reader import TsConfig, TsConfigReader
from .package_reader import PackageJson, PackageReader
from .module_resolver import ModuleResolver

__all__ = [
    "TsConfig",
    "TsConfigReader",
    "PackageJson",
    "PackageReader",
    "ModuleResolver",
]
