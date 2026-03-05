"""
Indexing Task Node entity - intermediate storage for graph nodes.
"""
from typing import Optional, List, TYPE_CHECKING
from uuid import UUID

from sqlmodel import Field, Relationship, Column
from sqlalchemy.dialects.postgresql import JSONB

from .base import BaseEntityMixin
from ..utils.settings import settings

if TYPE_CHECKING:
    from .indexing_task import IndexingTask


class IndexingTaskNode(BaseEntityMixin, table=True):
    """
    Represents a code entity node extracted during analysis.
    
    Stores nodes in PostgreSQL as intermediate state before
    pushing to Neo4j. This allows crash recovery and resumable
    sync operations.
    
    Node types include: REPOSITORY, FILE, CLASS, FUNCTION, METHOD,
    VARIABLE, IMPORT, MODULE, etc.
    """
    __tablename__ = "indexing_task_nodes"
    __table_args__ = {"schema": settings.database_schema}

    # Foreign Keys
    task_id: UUID = Field(
        foreign_key=f"{settings.database_schema}.indexing_tasks.id",
        nullable=False,
        index=True
    )
    file_id: Optional[UUID] = Field(
        foreign_key=f"{settings.database_schema}.indexing_task_files.id",
        default=None,
        index=True
    )
    
    # Node Identification
    node_id: str = Field(nullable=False, max_length=500, index=True)
    node_type: str = Field(nullable=False, max_length=50, index=True)
    name: str = Field(nullable=False, max_length=500)
    qualified_name: Optional[str] = Field(default=None, max_length=1000)
    
    # Location Information
    file_path: Optional[str] = Field(default=None, max_length=2000)
    start_line: Optional[int] = Field(default=None)
    end_line: Optional[int] = Field(default=None)
    
    # Code Content
    code_snippet: Optional[str] = Field(default=None, max_length=20000)
    docstring: Optional[str] = Field(default=None, max_length=10000)
    
    # Language
    language: Optional[str] = Field(default=None, max_length=50)
    
    # Additional Properties (flexible JSONB storage)
    properties: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    
    # Embedding (stored as JSON array, will be pushed to Qdrant)
    embedding_vector: Optional[List[float]] = Field(default=None, sa_column=Column(JSONB))
    embedding_text: Optional[str] = Field(default=None, max_length=20000)
    
    # Sync Status
    pushed_to_neo4j: bool = Field(default=False, index=True)
    pushed_to_qdrant: bool = Field(default=False, index=True)
    
    # Relationship
    task: "IndexingTask" = Relationship(back_populates="nodes")
