"""
Complexity detector for TypeScript/JavaScript code.

This module detects functions and methods with high cyclomatic complexity,
which indicates code that may be difficult to understand and maintain.
"""

from typing import Any, Dict, List

from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind
from ...base import BaseIssueDetector


class ComplexityDetector(BaseIssueDetector):
    """
    Detect functions and methods with high cyclomatic complexity.

    Cyclomatic complexity measures the number of linearly independent paths
    through a program's source code. High complexity indicates code that is
    difficult to understand, test, and maintain.
    """

    def __init__(self, threshold: int = 10):
        """
        Initialize the complexity detector.

        Args:
            threshold: Complexity threshold (default: 10)
        """
        super().__init__()
        self.threshold = threshold

    def get_name(self) -> str:
        """Return detector name."""
        return "TypeScriptComplexityDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["javascript", "typescript"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect high complexity in functions and methods.

        Args:
            node: Node to check (NodeInfo instance)
            context: Analysis context with file, span, etc.

        Returns:
            List of detected issues
        """
        if not isinstance(node, NodeInfo):
            return []

        # Only check function and method nodes
        if node.kind not in (NodeKind.FUNCTION, NodeKind.METHOD):
            return []

        # Get cyclomatic complexity from metadata
        complexity = node.metadata.get("cyclomatic_complexity", 0)

        if complexity > self.threshold:
            severity = self._determine_severity(complexity)

            issue = Issue(
                severity=severity,
                category=IssueCategory.COMPLEXITY,
                message=f"Function '{node.name}' has high cyclomatic complexity: {complexity}",
                file=node.file,
                language=node.language,
                span=node.span,
                entity_id=node.id,
                metadata={
                    "complexity": complexity,
                    "threshold": self.threshold,
                    "recommendation": self._get_recommendation(complexity),
                },
            )
            return [issue]

        return []

    def _determine_severity(self, complexity: int) -> IssueSeverity:
        """
        Determine issue severity based on complexity value.

        Args:
            complexity: Cyclomatic complexity value

        Returns:
            Issue severity level
        """
        if complexity > 20:
            return IssueSeverity.ERROR
        elif complexity > 15:
            return IssueSeverity.WARNING
        else:
            return IssueSeverity.INFO

    def _get_recommendation(self, complexity: int) -> str:
        """
        Get recommendation for reducing complexity.

        Args:
            complexity: Cyclomatic complexity value

        Returns:
            Recommendation text
        """
        if complexity > 20:
            return (
                "This function is very complex and should be refactored immediately. "
                "Consider breaking it into smaller functions, extracting conditional "
                "logic, or using early returns to reduce nesting."
            )
        elif complexity > 15:
            return (
                "This function is moderately complex. Consider refactoring by "
                "extracting helper functions or simplifying conditional logic."
            )
        else:
            return (
                "This function exceeds the recommended complexity threshold. "
                "Consider minor refactoring to improve readability."
            )
