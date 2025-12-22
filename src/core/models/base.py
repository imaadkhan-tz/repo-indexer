"""
Base types and common data structures.
"""

from typing import Dict

from pydantic import BaseModel


class Span(BaseModel):
    """Source code location (line and column)."""
    model_config = {"frozen": True}

    start_line: int
    start_col: int
    end_line: int
    end_col: int

    def to_dict(self) -> Dict[str, int]:
        """Convert to dictionary representation."""
        return {
            "start_line": self.start_line,
            "start_col": self.start_col,
            "end_line": self.end_line,
            "end_col": self.end_col,
        }

    def __str__(self) -> str:
        return f"{self.start_line}:{self.start_col}-{self.end_line}:{self.end_col}"
