"""
Long function detector for Python code.

Detects functions that exceed a reasonable length threshold,
which may indicate a need for refactoring.
"""

import ast
from typing import Any, Dict, List

from ...base import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory


class LongFunctionDetector(BaseIssueDetector):
    """
    Detect excessively long functions.
    
    Long functions are harder to understand, test, and maintain.
    This detector identifies functions that exceed a specified
    line count threshold.
    
    Attributes:
        threshold: Maximum acceptable function length in lines
    """

    def __init__(self, threshold: int = 50):
        """
        Initialize the long function detector.
        
        Args:
            threshold: Maximum acceptable function length (default: 50 lines)
        """
        super().__init__()
        self.threshold = threshold

    def get_name(self) -> str:
        """Return detector name."""
        return "PythonLongFunctionDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["python"]  # Can be extended

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect long functions.
        
        Args:
            node: AST node to check
            context: Analysis context with file, span, etc.
            
        Returns:
            List of detected issues
        """
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return []

        if hasattr(node, "end_lineno") and hasattr(node, "lineno"):
            end_line = node.end_lineno
            start_line = node.lineno
            if end_line is not None and start_line is not None:
                length = end_line - start_line
            else:
                return []
            if length > self.threshold:
                return [Issue(
                    severity=IssueSeverity.INFO,
                    category=IssueCategory.CODE_SMELL,
                    message=f"Function '{node.name}' is too long: {length} lines",
                    file=context.get("file", ""),
                    language=context.get("language", "unknown"),
                    span=context.get("span"),
                    entity_id=context.get("entity_id"),
                    metadata={"length": length, "threshold": self.threshold}
                )]
        return []
