"""
Python language support package.

Provides Python language support for code analysis, including AST parsing,
import resolution, reference tracking, and code entity extraction.

This module automatically registers Python support with the language registry.

Organization:
- analyzer.py: Main Python analyzer
- analyzers/: AST visitor, import resolver, reference tracker
- builders/: Node and edge builders
- detectors/: Issue detectors
- utils.py: Utility functions
"""

from .analyzer import PythonAnalyzer
from .analyzers import PythonImportResolver, ReferenceTracker
from .utils import is_package_dir, rel_module_name
from .detectors import (
    ComplexityDetector,
    DocumentationDetector,
    LongFunctionDetector,
    TooManyParametersDetector,
    DEFAULT_PYTHON_DETECTORS,
)

# Register Python language with the registry
from ..registry import get_registry

registry = get_registry()
registry.register(
    language_name="python",
    analyzer_class=PythonAnalyzer,
    extensions=['.py', '.pyx', '.pyi']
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
    "PythonAnalyzer",
    "PythonImportResolver",
    "ReferenceTracker",
    "is_package_dir",
    "rel_module_name",
    "ComplexityDetector",
    "DocumentationDetector",
    "LongFunctionDetector",
    "TooManyParametersDetector",
    "DEFAULT_PYTHON_DETECTORS",
]
