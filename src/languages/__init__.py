"""
Languages package for multi-language code analysis.

This package provides:
- Base classes for language-specific analyzers
- Language registry for managing supported languages
- Factory classes for creating analyzers
- Language-specific implementations (Python, TypeScript, etc.)
"""

from .base import (
    BaseLanguageAnalyzer,
    BaseASTVisitor,
    BaseNodeBuilder,
    BaseEdgeBuilder,
    BaseImportResolver,
    BaseReferenceTracker,
    BaseIssueDetector,
)
from .registry import LanguageRegistry, get_registry
from .factory import AnalyzerFactory, DetectorFactory

__all__ = [
    # Base classes
    "BaseLanguageAnalyzer",
    "BaseASTVisitor",
    "BaseNodeBuilder",
    "BaseEdgeBuilder",
    "BaseImportResolver",
    "BaseReferenceTracker",
    "BaseIssueDetector",
    # Registry
    "LanguageRegistry",
    "get_registry",
    # Factory
    "AnalyzerFactory",
    "DetectorFactory",
]
