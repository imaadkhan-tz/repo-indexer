"""
Too many parameters detector for Java code.

Detects methods with excessive parameters, which can
indicate poor interface design and reduced code clarity.
"""

from typing import Any, Dict, List
from ...detector import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind


class TooManyParametersDetector(BaseIssueDetector):
    """Detect methods with too many parameters."""

    def __init__(self, max_parameters: int = 5):
        super().__init__()
        self.max_parameters = max_parameters

    def get_name(self) -> str:
        return "JavaTooManyParametersDetector"

    def get_supported_languages(self) -> List[str]:
        return ["java"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        if not isinstance(node, NodeInfo):
            return []

        if node.kind != NodeKind.METHOD:
            return []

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
        if param_count > 8:
            return IssueSeverity.ERROR
        elif param_count > 6:
            return IssueSeverity.WARNING
        else:
            return IssueSeverity.INFO

    def _get_recommendation(self, param_count: int) -> str:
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
