"""
Python detectors package.

Collection of code quality detectors for Python language including
complexity, documentation, function length, and parameter count checks.
"""

from .complexity_detector import ComplexityDetector
from .documentation_detector import DocumentationDetector
from .long_function_detector import LongFunctionDetector
from .too_many_parameters_detector import TooManyParametersDetector


# Default detector registry for Python
DEFAULT_PYTHON_DETECTORS = [
    ComplexityDetector(threshold=10),
    DocumentationDetector(),
    LongFunctionDetector(threshold=50),
    TooManyParametersDetector(threshold=5),
]


__all__ = [
    "ComplexityDetector",
    "DocumentationDetector",
    "LongFunctionDetector",
    "TooManyParametersDetector",
    "DEFAULT_PYTHON_DETECTORS",
]
