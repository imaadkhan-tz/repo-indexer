"""
Core data models and types used across the entire codebase.

This package contains language-agnostic data structures that can be used
for any programming language analysis.
"""

from .base import Span
from .edges import Edge
from .enums import EdgeType, IssueCategory, IssueSeverity, NodeKind
from .issues import Issue
from .metrics import AnalysisMetrics
from .nodes import ContentNode, NodeInfo, VectorNode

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
]
