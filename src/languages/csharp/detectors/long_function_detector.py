"""
Long function detector for C# code.

This module detects methods that are too long, which can indicate
poor code organization and reduced maintainability.
"""

from typing import Any, Dict, List
from ...detector import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind


class LongFunctionDetector(BaseIssueDetector):
    """
    Detect methods that exceed recommended length.

    Long methods are harder to understand, test, and maintain. They often
    indicate that a method is doing too much and should be broken down into
    smaller, more focused methods.
    """

    def __init__(self, max_lines: int = 50):
        """
        Initialize the long function detector.

        Args:
            max_lines: Maximum recommended lines for a method (default: 50)
        """
        super().__init__()
        self.max_lines = max_lines

    def get_name(self) -> str:
        """Return detector name."""
        return "CSharpLongFunctionDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["csharp"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect methods exceeding the maximum line count.

        Args:
            node: Node to check (NodeInfo instance)
            context: Analysis context with file, span, etc.

        Returns:
            List of detected issues
        """
        # For C#, we work with NodeInfo objects
        if not isinstance(node, NodeInfo):
            return []

        # Only check method nodes
        if node.kind != NodeKind.METHOD:
            return []

        # Calculate lines of code
        lines = self._get_lines_of_code(node)

        if lines > self.max_lines:
            severity = self._determine_severity(lines)

            issue = Issue(
                severity=severity,
                category=IssueCategory.MAINTAINABILITY,
                message=f"Method '{node.name}' is too long: {lines} lines",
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
        Calculate the number of lines in a method.

        Args:
            node: Method node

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
        Determine issue severity based on method length.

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
        Get recommendation for reducing method length.

        Args:
            lines: Number of lines of code

        Returns:
            Recommendation text
        """
        if lines > 100:
            return (
                "This method is extremely long and should be refactored immediately. "
                "Break it into smaller, focused methods with clear responsibilities. "
                "Consider using the Extract Method refactoring pattern."
            )
        elif lines > 75:
            return (
                "This method is very long. Consider breaking it into smaller methods "
                "to improve readability and maintainability."
            )
        else:
            return (
                "This method exceeds the recommended length. Consider extracting "
                "some logic into helper methods."
            )
