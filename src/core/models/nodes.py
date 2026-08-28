"""
Node models for the code graph structure.
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from .base import Span
from .enums import NodeKind


class NodeInfo(BaseModel):
    """Information about a code entity (language-agnostic)."""
    id: str
    kind: NodeKind
    qname: str  # Qualified name
    name: str
    file: str
    language: str = "unknown"
    span: Optional[Span] = None
    hash: Optional[str] = None
    repo_namespace: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        result = {
            "id": self.id,
            "kind": self.kind.value,
            "qname": self.qname,
            "name": self.name,
            "file": self.file,
            "language": self.language,
            "span": self.span.to_dict() if self.span else None,
            "hash": self.hash or "",
            **{k: v for k, v in self.metadata.items() if k not in {"id", "kind", "qname", "name", "file", "language", "span", "hash"}},
        }
        if self.repo_namespace:
            result["repo_namespace"] = self.repo_namespace
        return result


class ContentNode(BaseModel):
    """Content associated with a code entity."""
    id: str
    owner_id: str
    owner_kind: NodeKind
    owner_qname: str
    file: str
    code: str = ""
    docstring: str = ""
    text_for_embedding: str = ""
    language: str = "unknown"
    repo_namespace: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        result = {
            "id": self.id,
            "kind": NodeKind.CONTENT.value,
            "owner_id": self.owner_id,
            "owner_kind": self.owner_kind.value,
            "owner_qname": self.owner_qname,
            "file": self.file,
            "code": self.code,
            "docstring": self.docstring,
            "text_for_embedding": self.text_for_embedding,
            "language": self.language,
            "hash": "",
        }
        if self.repo_namespace:
            result["repo_namespace"] = self.repo_namespace
        return result


class VectorNode(BaseModel):
    """Vector embedding for semantic search."""
    id: str
    owner_id: str
    node_kind: NodeKind = NodeKind.VECTOR
    dim: int
    model_name: str
    embedding: List[float]
    repo_namespace: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        result = {
            "id": self.id,
            "kind": self.node_kind.value,
            "owner_id": self.owner_id,
            "dim": self.dim,
            "model_name": self.model_name,
            "embedding": self.embedding,
            "hash": "",
        }
        if self.repo_namespace:
            result["repo_namespace"] = self.repo_namespace
        return result
