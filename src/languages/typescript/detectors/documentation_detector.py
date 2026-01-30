"""
Documentation detector for TypeScript/JavaScript code.

This module detects classes, functions, and methods that lack proper
JSDoc/TSDoc documentation, which makes code harder to understand and maintain.
"""

from typing import Any, Dict, List

from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind
from ...base import BaseIssueDetector


class DocumentationDetector(BaseIssueDetector):
    """
    Detect classes, functions, and methods lacking proper JSDoc/TSDoc documentation.

    Good documentation is essential for code maintainability and helps
    other developers understand the purpose and usage of code entities.
    """

    def __init__(
        self,
        check_classes: bool = True,
        check_functions: bool = True,
        check_methods: bool = True,
        check_interfaces: bool = False,
    ):
        """
        Initialize the documentation detector.

        Args:
            check_classes: Whether to check class documentation
            check_functions: Whether to check function documentation
            check_methods: Whether to check method documentation
            check_interfaces: Whether to check interface documentation
        """
        super().__init__()
        self.check_classes = check_classes
        self.check_functions = check_functions
        self.check_methods = check_methods
        self.check_interfaces = check_interfaces

    def get_name(self) -> str:
        """Return detector name."""
        return "TypeScriptDocumentationDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["javascript", "typescript"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect entities without proper JSDoc/TSDoc documentation.

        Args:
            node: Node to check (NodeInfo instance)
            context: Analysis context with file, span, etc.

        Returns:
            List of detected issues
        """
        if not isinstance(node, NodeInfo):
            return []

        # Check classes
        if self.check_classes and node.kind == NodeKind.CLASS:
            if not self._has_documentation(node):
                return [self._create_issue(node, "class")]

        # Check functions (only exported ones for JS/TS)
        elif self.check_functions and node.kind == NodeKind.FUNCTION:
            if node.metadata.get("is_exported", False) and not self._has_documentation(node):
                return [self._create_issue(node, "function")]

        # Check methods
        elif self.check_methods and node.kind == NodeKind.METHOD:
            if self._is_public_method(node) and not self._has_documentation(node):
                return [self._create_issue(node, "method")]

        # Check interfaces
        elif self.check_interfaces and node.kind == NodeKind.INTERFACE:
            if not self._has_documentation(node):
                return [self._create_issue(node, "interface")]

        return []

    def _has_documentation(self, node: NodeInfo) -> bool:
        """
        Check if a node has JSDoc/TSDoc documentation.

        Args:
            node: Node to check

        Returns:
            True if node has documentation, False otherwise
        """
        docstring = node.metadata.get("docstring", "")
        if docstring and docstring.strip():
            return True

        has_doc = node.metadata.get("has_documentation", False)
        return has_doc

    def _is_public_method(self, node: NodeInfo) -> bool:
        """
        Check if a method is public (not prefixed with underscore or marked private).

        Args:
            node: Method node

        Returns:
            True if the method is public
        """
        # In JS/TS, private methods start with # or have 'private' keyword
        if node.name.startswith('#') or node.name.startswith('_'):
            return False

        is_private = node.metadata.get("is_private", False)
        return not is_private

    def _create_issue(self, node: NodeInfo, entity_type: str) -> Issue:
        """
        Create a documentation issue.

        Args:
            node: Node missing documentation
            entity_type: Type of entity (class, function, method, interface)

        Returns:
            Issue instance
        """
        # Exported entities get higher severity
        is_exported = node.metadata.get("is_exported", False)
        severity = IssueSeverity.WARNING if is_exported else IssueSeverity.INFO

        return Issue(
            severity=severity,
            category=IssueCategory.DOCUMENTATION,
            message=f"{entity_type.capitalize()} '{node.name}' lacks JSDoc/TSDoc documentation",
            file=node.file,
            language=node.language,
            span=node.span,
            entity_id=node.id,
            metadata={
                "entity_type": entity_type,
                "is_exported": is_exported,
                "recommendation": (
                    f"Add a JSDoc/TSDoc comment to describe the {entity_type}'s "
                    f"purpose, parameters, and return value."
                ),
            },
        )
