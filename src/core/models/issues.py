"""
Issue models for code quality analysis.
"""

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field

from .base import Span
from .enums import IssueCategory, IssueSeverity


class Issue(BaseModel):
    """Code quality issue."""
    severity: IssueSeverity
    category: IssueCategory
    message: str
    file: str
    language: str = "unknown"
    span: Optional[Span] = None
    entity_id: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "severity": self.severity.value,
            "category": self.category.value,
            "message": self.message,
            "file": self.file,
            "language": self.language,
            "span": self.span.to_dict() if self.span else None,
            "entity_id": self.entity_id,
            "metadata": self.metadata,
        }
