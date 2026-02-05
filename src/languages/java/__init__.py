from .analyzer import JavaAnalyzer
from .analyzers import JavaASTVisitor, JavaImportResolver
from .builders import NodeBuilder, EdgeBuilder
from .detectors import (
    ComplexityDetector,
    DocumentationDetector,
    LongFunctionDetector,
    TooManyParametersDetector,
)

# Register detectors with factory
# (Language registration is handled by registry._initialize_default_languages)
from ..factory import DetectorFactory

for detector_class in [
    ComplexityDetector,
    DocumentationDetector,
    LongFunctionDetector,
    TooManyParametersDetector,
]:
    DetectorFactory.register_detector(detector_class())

__all__ = [
    "JavaAnalyzer",
    "JavaASTVisitor",
    "JavaImportResolver",
    "NodeBuilder",
    "EdgeBuilder",
    "ComplexityDetector",
    "DocumentationDetector",
    "LongFunctionDetector",
    "TooManyParametersDetector",
]
