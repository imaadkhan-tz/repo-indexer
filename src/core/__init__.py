"""
Core package containing shared models, types, and utilities.

This package provides language-agnostic data structures used across
the entire indexer service.
"""

from .models import (
    # Enums
    NodeKind,
    EdgeType,
    IssueSeverity,
    IssueCategory,
    # Base types
    Span,
    # Nodes
    NodeInfo,
    ContentNode,
    VectorNode,
    # Edges
    Edge,
    # Issues
    Issue,
    # Metrics
    AnalysisMetrics,
)
from .utils import sha1_text, read_file_content
from .service_registry import ServiceRegistry

__all__ = [
    # Enums
    "NodeKind",
    "EdgeType",
    "IssueSeverity",
    "IssueCategory",
    # Base types
    "Span",
    # Nodes
    "NodeInfo",
    "ContentNode",
    "VectorNode",
    # Edges
    "Edge",
    # Issues
    "Issue",
    # Metrics
    "AnalysisMetrics",
    # Utils
    "sha1_text",
    "read_file_content",
    # Registry
    "ServiceRegistry",
]
