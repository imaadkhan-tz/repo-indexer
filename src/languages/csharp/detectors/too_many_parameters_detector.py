"""
Too many parameters detector for C# code.

This module detects methods with excessive parameters, which can
indicate poor interface design and reduced code clarity.
"""

from typing import Any, Dict, List
from ...detector import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind


class TooManyParametersDetector(BaseIssueDetector):
    """
    Detect methods with too many parameters.

    Methods with many parameters are difficult to understand and use correctly.
    They often indicate that a method is trying to do too much or that related
    parameters should be grouped into objects.
    """

    def __init__(self, max_parameters: int = 5):
        """
        Initialize the too many parameters detector.

        Args:
            max_parameters: Maximum recommended parameters (default: 5)
        """
        super().__init__()
        self.max_parameters = max_parameters

    def get_name(self) -> str:
        """Return detector name."""
        return "CSharpTooManyParametersDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["csharp"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect methods with excessive parameters.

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

        # Get parameter count from metadata
        param_count = node.metadata.get("parameter_count", 0)

        if param_count > self.max_parameters:
            severity = self._determine_severity(param_count)

            issue = Issue(
                severity=severity,
                category=IssueCategory.CODE_SMELL,
                message=f"Method '{node.name}' has too many parameters: {param_count}",
                file=node.file,
                language=node.language,
                span=node.span,
                entity_id=node.id,
                metadata={
                    "parameter_count": param_count,
                    "max_parameters": self.max_parameters,
                    "recommendation": self._get_recommendation(param_count),
                },
            )
            return [issue]

        return []

    def _determine_severity(self, param_count: int) -> IssueSeverity:
        """
        Determine issue severity based on parameter count.

        Args:
            param_count: Number of parameters

        Returns:
            Issue severity level
        """
        if param_count > 8:
            return IssueSeverity.ERROR
        elif param_count > 6:
            return IssueSeverity.WARNING
        else:
            return IssueSeverity.INFO

    def _get_recommendation(self, param_count: int) -> str:
        """
        Get recommendation for reducing parameters.

        Args:
            param_count: Number of parameters

        Returns:
            Recommendation text
        """
        if param_count > 8:
            return (
                "This method has far too many parameters and should be refactored immediately. "
                "Consider using the Parameter Object or Builder pattern to group related "
                "parameters. This will significantly improve code readability and maintainability."
            )
        elif param_count > 6:
            return (
                "This method has too many parameters. Consider grouping related parameters "
                "into objects or using the Parameter Object pattern."
            )
        else:
            return (
                "This method exceeds the recommended parameter count. Consider refactoring "
                "to reduce the number of parameters."
            )
