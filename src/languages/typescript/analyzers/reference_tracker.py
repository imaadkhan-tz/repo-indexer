"""
Reference tracker for TypeScript/JavaScript.

Tracks references to code entities for analytics and ranking.
"""

from typing import Dict, List, Tuple

from ...base import BaseReferenceTracker


class TypeScriptReferenceTracker(BaseReferenceTracker):
    """
    Tracks references to code entities.

    Used for:
    - Counting how often entities are referenced
    - Identifying highly-referenced code
    - Analytics and reporting
    """

    def __init__(self):
        """Initialize the reference tracker."""
        super().__init__()
        self.references: Dict[str, int] = {}

    def record_reference(self, qualified_name: str) -> None:
        """
        Record a reference to an entity.

        Args:
            qualified_name: Fully qualified name of the referenced entity
        """
        if qualified_name in self.references:
            self.references[qualified_name] += 1
        else:
            self.references[qualified_name] = 1

    def get_reference_count(self, qualified_name: str) -> int:
        """
        Get the number of references to an entity.

        Args:
            qualified_name: Fully qualified name of the entity

        Returns:
            Number of references
        """
        return self.references.get(qualified_name, 0)

    def get_top_references(self, limit: int = 10) -> List[Tuple[str, int]]:
        """
        Get the most referenced entities.

        Args:
            limit: Maximum number of results to return

        Returns:
            List of (qualified_name, count) tuples sorted by count descending
        """
        sorted_refs = sorted(
            self.references.items(),
            key=lambda x: x[1],
            reverse=True
        )
        return sorted_refs[:limit]

    def get_all_references(self) -> Dict[str, int]:
        """
        Get all reference counts.

        Returns:
            Dictionary mapping qualified names to reference counts
        """
        return self.references.copy()

    def clear(self) -> None:
        """Clear all tracked references."""
        self.references.clear()
