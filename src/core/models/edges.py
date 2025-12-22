"""
Edge models for the code graph relationships.
"""

from typing import Any, Dict

from pydantic import BaseModel, Field

from .enums import EdgeType


class Edge(BaseModel):
    """A relationship between two nodes."""
    src_id: str
    dst_id: str
    edge_type: EdgeType
    properties: Dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "src": self.src_id,
            "dst": self.dst_id,
            "type": self.edge_type.value,
            **self.properties,
        }
