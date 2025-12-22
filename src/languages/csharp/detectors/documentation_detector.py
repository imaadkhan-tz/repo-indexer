"""
Documentation detector for C# code.

This module detects classes and methods that lack proper documentation,
which makes code harder to understand and maintain.
"""

from typing import Any, Dict, List
from ...detector import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory, NodeInfo, NodeKind


class DocumentationDetector(BaseIssueDetector):
    """
    Detect classes and methods lacking proper documentation.

    Good documentation is essential for code maintainability and helps
    other developers understand the purpose and usage of code entities.
    """

    def __init__(self, check_classes: bool = True, check_methods: bool = True):
        """
        Initialize the documentation detector.

        Args:
            check_classes: Whether to check class documentation
            check_methods: Whether to check method documentation
        """
        super().__init__()
        self.check_classes = check_classes
        self.check_methods = check_methods

    def get_name(self) -> str:
        """Return detector name."""
        return "CSharpDocumentationDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["csharp"]

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect entities without proper documentation.

        Args:
            node: Node to check (NodeInfo instance)
            context: Analysis context with file, span, etc.

        Returns:
            List of detected issues
        """
        # For C#, we work with NodeInfo objects
        if not isinstance(node, NodeInfo):
            return []

        # Check classes if enabled
        if self.check_classes and node.kind == NodeKind.CLASS:
            if not self._has_documentation(node):
                issue = Issue(
                    severity=IssueSeverity.INFO,
                    category=IssueCategory.DOCUMENTATION,
                    message=f"Class '{node.name}' lacks documentation",
                    file=node.file,
                    language=node.language,
                    span=node.span,
                    entity_id=node.id,
                    metadata={
                        "entity_type": "class",
                        "recommendation": "Add XML documentation comments to describe the class purpose and usage.",
                    },
                )
                return [issue]

        # Check methods if enabled
        elif self.check_methods and node.kind == NodeKind.METHOD:
            # Skip special methods (constructors, properties)
            if self._is_special_method(node.name):
                return []

            if not self._has_documentation(node):
                # Determine severity based on method visibility
                severity = self._determine_severity(node)

                issue = Issue(
                    severity=severity,
                    category=IssueCategory.DOCUMENTATION,
                    message=f"Method '{node.name}' lacks documentation",
                    file=node.file,
                    language=node.language,
                    span=node.span,
                    entity_id=node.id,
                    metadata={
                        "entity_type": "method",
                        "recommendation": "Add XML documentation comments to describe parameters, return value, and behavior.",
                    },
                )
                return [issue]

        return []

    def _has_documentation(self, node: NodeInfo) -> bool:
        """
        Check if a node has documentation.

        Args:
            node: Node to check

        Returns:
            True if node has documentation, False otherwise
        """
        # Check for docstring in metadata
        docstring = node.metadata.get("docstring", "")
        if docstring and docstring.strip():
            return True

        # Check for documentation in metadata
        has_doc = node.metadata.get("has_documentation", False)
        return has_doc

    def _is_special_method(self, name: str) -> bool:
        """
        Check if a method name indicates a special method.

        Args:
            name: Method name

        Returns:
            True if it's a special method (constructor, property, etc.)
        """
        # Skip constructors, finalizers, and property getters/setters
        special_prefixes = [
            ".ctor",  # Constructor
            "~",      # Finalizer
            "get_",   # Property getter
            "set_",   # Property setter
            "add_",   # Event add
            "remove_", # Event remove
        ]

        return any(name.startswith(prefix) for prefix in special_prefixes)

    def _determine_severity(self, node: NodeInfo) -> IssueSeverity:
        """
        Determine issue severity based on method characteristics.

        Args:
            node: Method node

        Returns:
            Issue severity level
        """
        # Public methods should have documentation (higher severity)
        is_public = node.metadata.get("is_public", False)
        if is_public:
            return IssueSeverity.WARNING

        # Private/internal methods - lower severity
        return IssueSeverity.INFO
