"""
Long function detector for TypeScript/JavaScript code.

This module detects functions and methods that are too long, which can
indicate poor code organization and reduced maintainability.
"""

from typing import Any, Dict, List

from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind
from ...base import BaseIssueDetector


class LongFunctionDetector(BaseIssueDetector):
    """
    Detect functions and methods that exceed recommended length.

    Long functions are harder to understand, test, and maintain. They often
    indicate that a function is doing too much and should be broken down into
    smaller, more focused functions.
    """

    def __init__(self, max_lines: int = 50):
        """
        Initialize the long function detector.

        Args:
            max_lines: Maximum recommended lines for a function (default: 50)
        """
        super().__init__()
        self.max_lines = max_lines

    def get_name(self) -> str:
        """Return detector name."""
        return "TypeScriptLongFunctionDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["javascript", "typescript"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect functions and methods exceeding the maximum line count.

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

        lines = self._get_lines_of_code(node)

        if lines > self.max_lines:
            severity = self._determine_severity(lines)

            issue = Issue(
                severity=severity,
                category=IssueCategory.MAINTAINABILITY,
                message=f"Function '{node.name}' is too long: {lines} lines",
                file=node.file,
                language=node.language,
                span=node.span,
                entity_id=node.id,
                metadata={
                    "lines_of_code": lines,
                    "max_lines": self.max_lines,
                    "recommendation": self._get_recommendation(lines),
                },
            )
            return [issue]

        return []

    def _get_lines_of_code(self, node: NodeInfo) -> int:
        """
        Calculate the number of lines in a function.

        Args:
            node: Function or method node

        Returns:
            Number of lines of code
        """
        # Try to get from metadata first
        loc = node.metadata.get("lines_of_code", 0)
        if loc > 0:
            return loc

        # Calculate from span if available
        if node.span:
            return node.span.end_line - node.span.start_line + 1

        return 0

    def _determine_severity(self, lines: int) -> IssueSeverity:
        """
        Determine issue severity based on function length.

        Args:
            lines: Number of lines of code

        Returns:
            Issue severity level
        """
        if lines > 100:
            return IssueSeverity.ERROR
        elif lines > 75:
            return IssueSeverity.WARNING
        else:
            return IssueSeverity.INFO

    def _get_recommendation(self, lines: int) -> str:
        """
        Get recommendation for reducing function length.

        Args:
            lines: Number of lines of code

        Returns:
            Recommendation text
        """
        if lines > 100:
            return (
                "This function is extremely long and should be refactored immediately. "
                "Break it into smaller, focused functions with clear responsibilities. "
                "Consider using the Extract Function refactoring pattern."
            )
        elif lines > 75:
            return (
                "This function is very long. Consider breaking it into smaller functions "
                "to improve readability and maintainability."
            )
        else:
            return (
                "This function exceeds the recommended length. Consider extracting "
                "some logic into helper functions."
            )
