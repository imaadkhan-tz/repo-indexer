"""
Analyzer components for TypeScript/JavaScript language support.

This package contains:
- AST visitor for Tree-sitter syntax tree traversal
- Import resolver for ES6/CommonJS/TypeScript imports
- Export tracker for barrel file resolution
- Reference tracker for usage statistics
"""

from .ast_visitor import TypeScriptASTVisitor
from .import_resolver import TypeScriptImportResolver, ImportInfo, ImportKind
from .export_tracker import ExportTracker, ExportInfo, ExportKind
from .reference_tracker import TypeScriptReferenceTracker

__all__ = [
    "TypeScriptASTVisitor",
    "TypeScriptImportResolver",
    "ImportInfo",
    "ImportKind",
    "ExportTracker",
    "ExportInfo",
    "ExportKind",
    "TypeScriptReferenceTracker",
]
