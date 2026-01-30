"""
Issue detector components for TypeScript/JavaScript language support.

This package contains detectors for:
- Cyclomatic complexity
- Missing documentation (JSDoc/TSDoc)
- Long functions
- Too many parameters
"""

from .complexity_detector import ComplexityDetector
from .documentation_detector import DocumentationDetector
from .long_function_detector import LongFunctionDetector
from .too_many_parameters_detector import TooManyParametersDetector

__all__ = [
    "ComplexityDetector",
    "DocumentationDetector",
    "LongFunctionDetector",
    "TooManyParametersDetector",
]
