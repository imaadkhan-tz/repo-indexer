"""
TypeScript/JavaScript language support for the indexer.

This package provides analysis support for:
- TypeScript (.ts, .tsx)
- JavaScript (.js, .jsx, .mjs, .cjs)

Features:
- Tree-sitter based parsing
- ES6+ and TypeScript syntax support
- JSX/TSX support
- Path alias resolution via tsconfig.json
- CommonJS and ES6 module support
- Barrel file (re-export) resolution
"""

from .analyzer import TypeScriptAnalyzer
from .analyzers import (
    TypeScriptASTVisitor,
    TypeScriptImportResolver,
    ExportTracker,
    TypeScriptReferenceTracker,
)
from .builders import NodeBuilder, EdgeBuilder
from .detectors import (
    ComplexityDetector,
    DocumentationDetector,
    LongFunctionDetector,
    TooManyParametersDetector,
)

# Register TypeScript language with the registry
from ..registry import register_language

register_language(
    language_name="typescript",
    analyzer_class=TypeScriptAnalyzer,
    extensions=['.ts', '.tsx']
)

# Register JavaScript as a separate language using the same analyzer
register_language(
    language_name="javascript",
    analyzer_class=TypeScriptAnalyzer,
    extensions=['.js', '.jsx', '.mjs', '.cjs']
)

# Register detectors with factory
from ..factory import DetectorFactory

for detector_class in [
    ComplexityDetector,
    DocumentationDetector,
    LongFunctionDetector,
    TooManyParametersDetector,
]:
    DetectorFactory.register_detector(detector_class())

__all__ = [
    # Main analyzer
    "TypeScriptAnalyzer",
    # Analyzers
    "TypeScriptASTVisitor",
    "TypeScriptImportResolver",
    "ExportTracker",
    "TypeScriptReferenceTracker",
    # Builders
    "NodeBuilder",
    "EdgeBuilder",
    # Detectors
    "ComplexityDetector",
    "DocumentationDetector",
    "LongFunctionDetector",
    "TooManyParametersDetector",
]
