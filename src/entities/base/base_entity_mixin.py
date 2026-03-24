"""
Base entity mixin providing common fields for all entities.
"""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlmodel import SQLModel, Field, Column
from sqlalchemy import DateTime

def utcnow() -> datetime:
    """Get current UTC datetime."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class BaseEntityMixin(SQLModel, table=False):
    """
    Base mixin providing common fields for all database entities.
    
    Includes:
    - id: UUID primary key
    - is_active: Soft active flag
    - is_deleted: Soft delete flag
    - created_on: Creation timestamp
    - modified_on: Last modification timestamp
    """
    id: UUID = Field(default_factory=uuid4, primary_key=True, index=True)

    is_active: bool = Field(default=True, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)

    created_on: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=False),
    )
    modified_on: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=False),
        sa_column_kwargs={"onupdate": utcnow},
    )
