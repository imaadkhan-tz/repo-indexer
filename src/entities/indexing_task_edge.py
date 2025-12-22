"""
Indexing Task Edge entity - intermediate storage for graph edges.
"""
from typing import Optional, TYPE_CHECKING
from uuid import UUID

from sqlmodel import Field, Relationship, Column
from sqlalchemy.dialects.postgresql import JSONB

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .indexing_task import IndexingTask


class IndexingTaskEdge(BaseEntityMixin, table=True):
    """
    Represents a relationship edge between code entities.
    
    Stores edges in PostgreSQL as intermediate state before
    pushing to Neo4j. Enables crash recovery and resumable sync.
    
    Edge types include: CONTAINS, IMPORTS, CALLS, INHERITS,
    IMPLEMENTS, USES, INSTANTIATES, DEFINES, etc.
    """
    __tablename__ = "indexing_task_edges"
    __table_args__ = {"schema": settings.database_schema}

    # Foreign Key
    task_id: UUID = Field(
        foreign_key=f"{settings.database_schema}.indexing_tasks.id",
        nullable=False,
        index=True
    )
    
    # Edge Definition
    source_node_id: str = Field(nullable=False, max_length=500, index=True)
    target_node_id: str = Field(nullable=False, max_length=500, index=True)
    edge_type: str = Field(nullable=False, max_length=50, index=True)
    
    # Additional Properties
    properties: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    
    # Sync Status
    pushed_to_neo4j: bool = Field(default=False, index=True)
    
    # Relationship
    task: "IndexingTask" = Relationship(back_populates="edges")
