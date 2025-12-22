from .analyzer import CsharpAnalyzer
from .analyzers import CsharpASTVisitor, CsharpImportResolver
from .builders import NodeBuilder, EdgeBuilder
from .detectors import (
    ComplexityDetector,
    DocumentationDetector,
    LongFunctionDetector,
    TooManyParametersDetector,
)

# Register C# language with the registry
from ..registry import register_language

register_language(
    language_name="csharp",
    analyzer_class=CsharpAnalyzer,
    extensions=['.cs']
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
    "CsharpAnalyzer",
    "CsharpASTVisitor",
    "CsharpImportResolver",
    "NodeBuilder",
    "EdgeBuilder",
    "ComplexityDetector",
    "DocumentationDetector",
    "LongFunctionDetector",
    "TooManyParametersDetector",
]
