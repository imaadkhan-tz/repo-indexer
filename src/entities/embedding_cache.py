"""
Embedding Cache entity — caches embedding vectors by content hash.

Avoids re-computing embeddings for unchanged content across incremental runs.
"""
from datetime import datetime
from typing import Optional, List

from sqlmodel import Field, Column, Index
from sqlalchemy import DateTime
from sqlalchemy.dialects.postgresql import JSONB

from .base import BaseEntityMixin
from ..utils.settings import settings


class EmbeddingCacheEntry(BaseEntityMixin, table=True):
    __tablename__ = "embedding_cache"
    __table_args__ = (
        Index(
            "idx_embedding_cache_lookup",
            "content_hash",
            "model_name",
            unique=True,
        ),
        {"schema": settings.database_schema},
    )

    # SHA-256 of the text that was embedded
    content_hash: str = Field(nullable=False, max_length=64, index=True)

    # Model name (e.g., "all-MiniLM-L6-v2")
    model_name: str = Field(nullable=False, max_length=100)

    # Embedding dimension
    dim: int = Field(nullable=False)

    # The cached embedding vector (stored as JSON array)
    embedding: List[float] = Field(sa_column=Column(JSONB))

    # How many times this cache entry has been used
    hit_count: int = Field(default=0)

    # When this entry was last accessed
    last_accessed_at: Optional[datetime] = Field(
        default=None,
        sa_type=DateTime(timezone=False),
    )
