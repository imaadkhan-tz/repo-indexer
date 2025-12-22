"""
Documentation detector for Python code.

Detects missing docstrings in classes and functions to encourage
proper code documentation.
"""

import ast
from typing import Any, Dict, List

from ...base import BaseIssueDetector
from ....core.models import Issue, IssueSeverity, IssueCategory


class DocumentationDetector(BaseIssueDetector):
    """
    Detect missing documentation in code entities.
    
    Checks for docstrings in:
    - Functions and async functions
    - Classes
    - Methods
    
    Reports INFO level issues when documentation is missing.
    """

    def get_name(self) -> str:
        """Return detector name."""
        return "PythonDocumentationDetector"

    def get_supported_languages(self) -> List[str]:
        """Return list of supported languages."""
        return ["python"]  # Can be extended

    def detect(self, node: Any, context: Dict[str, Any]) -> List[Issue]:
        """
        Detect missing documentation.
        
        Args:
            node: AST node to check
            context: Analysis context with file, span, etc.
            
        Returns:
            List of detected issues
        """
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return []

        docstring = ast.get_docstring(node)
        if not docstring:
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            return [Issue(
                severity=IssueSeverity.INFO,
                category=IssueCategory.DOCUMENTATION,
                message=f"{kind.capitalize()} '{node.name}' lacks documentation",
                file=context.get("file", ""),
                language=context.get("language", "unknown"),
                span=context.get("span"),
                entity_id=context.get("entity_id"),
            )]
        return []
