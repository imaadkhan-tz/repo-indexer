"""
Metrics models for tracking analysis statistics.
"""

from typing import Any, Dict

from pydantic import BaseModel, Field


class AnalysisMetrics(BaseModel):
    """Metrics collected during code analysis."""
    total_files: int = 0
    total_lines: int = 0
    total_modules: int = 0
    total_classes: int = 0
    total_functions: int = 0
    total_methods: int = 0
    total_variables: int = 0
    total_imports: int = 0
    total_issues: int = 0
    files_by_language: Dict[str, int] = Field(default_factory=dict)

    def add_language_file(self, language: str) -> None:
        """Increment file count for a language."""
        if language:
            self.files_by_language[language] = self.files_by_language.get(language, 0) + 1

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "total_files": self.total_files,
            "total_lines": self.total_lines,
            "total_modules": self.total_modules,
            "total_classes": self.total_classes,
            "total_functions": self.total_functions,
            "total_methods": self.total_methods,
            "total_variables": self.total_variables,
            "total_imports": self.total_imports,
            "total_issues": self.total_issues,
            "files_by_language": self.files_by_language,
        }
