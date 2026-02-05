"""
Documentation detector for Java code.

Detects classes and methods that lack proper Javadoc documentation.
"""

from typing import Any, Dict, List
from ...detector import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind


class DocumentationDetector(BaseIssueDetector):
    """Detect classes and methods lacking proper Javadoc documentation."""

    def __init__(self, check_classes: bool = True, check_methods: bool = True):
        super().__init__()
        self.check_classes = check_classes
        self.check_methods = check_methods

    def get_name(self) -> str:
        return "JavaDocumentationDetector"

    def get_supported_languages(self) -> List[str]:
        return ["java"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        if not isinstance(node, NodeInfo):
            return []

        if self.check_classes and node.kind == NodeKind.CLASS:
            if not self._has_documentation(node):
                issue = Issue(
                    severity=IssueSeverity.INFO,
                    category=IssueCategory.DOCUMENTATION,
                    message=f"Class '{node.name}' lacks Javadoc documentation",
                    file=node.file,
                    language=node.language,
                    span=node.span,
                    entity_id=node.id,
                    metadata={
                        "entity_type": "class",
                        "recommendation": "Add Javadoc comments (/** ... */) to describe the class purpose and usage.",
                    },
                )
                return [issue]

        elif self.check_methods and node.kind == NodeKind.METHOD:
            if self._is_special_method(node):
                return []

            if not self._has_documentation(node):
                severity = self._determine_severity(node)

                issue = Issue(
                    severity=severity,
                    category=IssueCategory.DOCUMENTATION,
                    message=f"Method '{node.name}' lacks Javadoc documentation",
                    file=node.file,
                    language=node.language,
                    span=node.span,
                    entity_id=node.id,
                    metadata={
                        "entity_type": "method",
                        "recommendation": "Add Javadoc comments to describe parameters, return value, and behavior.",
                    },
                )
                return [issue]

        return []

    def _has_documentation(self, node: NodeInfo) -> bool:
        docstring = node.metadata.get("docstring", "")
        if docstring and docstring.strip():
            return True
        return node.metadata.get("has_documentation", False)

    def _is_special_method(self, node: NodeInfo) -> bool:
        if node.metadata.get("is_constructor", False):
            return True
        # Skip private/package-private methods
        modifiers = node.metadata.get("modifiers", [])
        if "private" in modifiers:
            return True
        return False

    def _determine_severity(self, node: NodeInfo) -> IssueSeverity:
        is_exported = node.metadata.get("is_exported", False)
        if is_exported:
            return IssueSeverity.WARNING
        return IssueSeverity.INFO
