"""
Database context for async SQLAlchemy sessions.
"""
from contextlib import asynccontextmanager
import logging
from typing import Optional

from sqlalchemy.ext.asyncio import create_async_engine, AsyncEngine
from sqlalchemy.orm import sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from src import settings

logger = logging.getLogger(__name__)


class DbContext:
    """
    Database context manager for async PostgreSQL connections.
    
    Provides connection pooling and session management for
    async database operations.
    """
    __engine__: Optional[AsyncEngine] = None
    __session_maker__ = None

    @staticmethod
    def initialize():
        """
        Initialize the database engine and session maker.
        
        Should be called once at application startup.
        """
        if DbContext.__engine__ is None:
            logger.info("Initializing database connection pool...")
            
            DbContext.__engine__ = create_async_engine(
                settings.database_url,
                echo=False,                    # Set True for SQL debugging
                pool_size=10,                  # Connections in pool
                max_overflow=20,               # Extra connections beyond pool_size
                pool_timeout=30,               # Wait time for connection
                pool_recycle=1800,             # Recycle connections after 30 min
                pool_pre_ping=True,            # Test connections before use
                pool_use_lifo=True,            # Better connection reuse
            )

            DbContext.__session_maker__ = sessionmaker(
                bind=DbContext.__engine__,
                class_=AsyncSession,
                expire_on_commit=False,        # Keep objects usable after commit
                autoflush=False,               # Explicit flush control
                autocommit=False,              # Explicit transaction control
            )
            
            logger.info("Database connection pool initialized")

    @staticmethod
    def get_engine() -> AsyncEngine:
        """
        Get the async database engine.
        
        Returns:
            AsyncEngine instance
        """
        DbContext.initialize()
        return DbContext.__engine__

    @staticmethod
    @asynccontextmanager
    async def get_session_async():
        """
        Get an async database session with automatic transaction management.
        
        Commits on successful exit, rolls back on exception.
        
        Yields:
            AsyncSession instance
        """
        DbContext.initialize()
        session: AsyncSession = DbContext.__session_maker__()
        try:
            yield session
            await session.commit()
        except Exception as e:
            await session.rollback()
            logger.exception("Database session error occurred")
            raise
        finally:
            await session.close()

    @staticmethod
    @asynccontextmanager
    async def get_session_no_commit():
        """
        Get an async database session without auto-commit.
        
        Use this when you need manual transaction control.
        
        Yields:
            AsyncSession instance
        """
        DbContext.initialize()
        session: AsyncSession = DbContext.__session_maker__()
        try:
            yield session
        except Exception as e:
            await session.rollback()
            logger.exception("Database session error occurred")
            raise
        finally:
            await session.close()

    @staticmethod
    async def dispose_engine():
        """
        Dispose of the engine and close all connections.
        
        Should be called at application shutdown.
        """
        if DbContext.__engine__ is not None:
            logger.info("Disposing database connection pool...")
            await DbContext.__engine__.dispose()
            DbContext.__engine__ = None
            DbContext.__session_maker__ = None
            logger.info("Database connection pool disposed")
