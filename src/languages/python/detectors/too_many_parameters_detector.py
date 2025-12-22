"""
Too many parameters detector for Python code.

Detects functions with excessive parameters that may indicate
poor design or the need for parameter objects.
"""

import ast
from typing import Any, Dict, List

from ...base import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory


class TooManyParametersDetector(BaseIssueDetector):
    """
    Detect functions with too many parameters.
    
    Functions with many parameters are harder to use and understand.
    This often indicates that the function is doing too much or that
    parameters should be grouped into objects.
    
    Attributes:
        threshold: Maximum acceptable number of parameters
    """

    def __init__(self, threshold: int = 5):
        """
        Initialize the parameters detector.
        
        Args:
            threshold: Maximum acceptable parameters (default: 5)
        """
        super().__init__()
        self.threshold = threshold

    def get_name(self) -> str:
        """Return detector name."""
        return "PythonTooManyParametersDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["python"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect functions with too many parameters.
        
        Args:
            node: AST node to check
            context: Analysis context with file, span, etc.
            
        Returns:
            List of detected issues
        """
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return []

        # Count parameters (excluding self/cls)
        param_count = len(node.args.args)
        if node.args.args and node.args.args[0].arg in ('self', 'cls'):
            param_count -= 1

        if param_count > self.threshold:
            return [Issue(
                severity=IssueSeverity.INFO,
                category=IssueCategory.CODE_SMELL,
                message=f"Function '{node.name}' has too many parameters: {param_count}",
                file=context.get("file", ""),
                language=context.get("language", "unknown"),
                span=context.get("span"),
                entity_id=context.get("entity_id"),
                metadata={"param_count": param_count, "threshold": self.threshold}
            )]
        return []
