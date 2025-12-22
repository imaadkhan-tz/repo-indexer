"""
Complexity detector for C# code.

This module detects methods with high cyclomatic complexity,
which indicates code that may be difficult to understand and maintain.
"""

from typing import Any, Dict, List
from ...detector import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind


class ComplexityDetector(BaseIssueDetector):
    """
    Detect methods with high cyclomatic complexity.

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
        return "CSharpComplexityDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["csharp"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect high complexity in methods.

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

        # Get cyclomatic complexity from metadata
        complexity = node.metadata.get("cyclomatic_complexity", 0)

        if complexity > self.threshold:
            severity = self._determine_severity(complexity)

            issue = Issue(
                severity=severity,
                category=IssueCategory.COMPLEXITY,
                message=f"Method '{node.name}' has high cyclomatic complexity: {complexity}",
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
                "This method is very complex and should be refactored immediately. "
                "Consider breaking it into smaller methods, extracting conditional "
                "logic into separate methods, or simplifying branching logic."
            )
        elif complexity > 15:
            return (
                "This method is moderately complex. Consider refactoring by "
                "extracting helper methods or simplifying conditional logic."
            )
        else:
            return (
                "This method exceeds the recommended complexity threshold. "
                "Consider minor refactoring to improve readability."
            )
