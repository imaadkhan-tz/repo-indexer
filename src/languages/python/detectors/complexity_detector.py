"""
Complexity detector for Python code.

Detects functions with high cyclomatic complexity that may be difficult
to understand and maintain.
"""

import ast
from typing import Any, Dict, List

from ...base import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory


class ComplexityDetector(BaseIssueDetector):
    """
    Detect functions with high cyclomatic complexity.
    
    Cyclomatic complexity is a measure of the number of independent paths
    through a function's code. Higher complexity indicates more difficult
    code to understand and maintain.
    
    Attributes:
        threshold: Complexity threshold above which to report issues
    """

    def __init__(self, threshold: int = 10):
        """
        Initialize the complexity detector.
        
        Args:
            threshold: Maximum acceptable complexity (default: 10)
        """
        super().__init__()
        self.threshold = threshold

    def get_name(self) -> str:
        """Return detector name."""
        return "PythonComplexityDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["python"]  # Can be extended to other languages

    def calculate_complexity(self, node: ast.AST) -> int:
        """
        Calculate cyclomatic complexity for a function.
        
        Counts decision points:
        - if/elif statements
        - for/while loops
        - except handlers
        - boolean operators (and/or)
        
        Args:
            node: AST node to analyze
            
        Returns:
            Cyclomatic complexity score
        """
        complexity = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.While, ast.For, ast.ExceptHandler)):
                complexity += 1
            elif isinstance(child, ast.BoolOp):
                complexity += len(child.values) - 1
        return complexity

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect high complexity in functions.
        
        Args:
            node: AST node to check
            context: Analysis context with file, span, etc.
            
        Returns:
            List of detected issues
        """
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return []

        complexity = self.calculate_complexity(node)
        if complexity > self.threshold:
            return [Issue(
                severity=IssueSeverity.WARNING,
                category=IssueCategory.COMPLEXITY,
                message=f"Function '{node.name}' has high complexity: {complexity}",
                file=context.get("file", ""),
                language=context.get("language", "unknown"),
                span=context.get("span"),
                entity_id=context.get("entity_id"),
                metadata={"complexity": complexity, "threshold": self.threshold}
            )]
        return []
