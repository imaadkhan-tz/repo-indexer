"""
Embedding module for semantic search vector generation.

This module provides language-agnostic embedding functionality for
generating vector representations of code entities.
"""

from .embedder import Embedder
from .cached_embedder import CachedEmbedder

__all__ = ["Embedder", "CachedEmbedder"]
