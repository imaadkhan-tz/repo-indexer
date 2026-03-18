"""
Service registry for managing singleton instances of shared services.

This module provides centralized initialization and access to shared
services like embedders and storage clients.
"""
import logging
import time
from typing import Optional

from ..embedding.embedder import Embedder, EMBEDDINGS_AVAILABLE
from ..embedding.cached_embedder import CachedEmbedder
from ..pipeline.storage_sync import Neo4jSync, QdrantSync
from ..utils.settings import settings
from ..utils.encryption import token_encryption

logger = logging.getLogger(__name__)


class ServiceRegistry:
    """
    Registry for shared service instances.
    
    Provides singleton access to:
    - Embedder (if available)
    - Neo4j sync client
    - Qdrant sync client
    """
    
    _embedder: Optional[Embedder] = None
    _neo4j_sync: Optional[Neo4jSync] = None
    _qdrant_sync: Optional[QdrantSync] = None
    _initialized: bool = False
    
    @classmethod
    def initialize(cls) -> None:
        """
        Initialize all shared services.
        
        Should be called once at application startup.
        """
        if cls._initialized:
            logger.warning("ServiceRegistry already initialized")
            return

        logger.info("Initializing service registry...")

        # Initialize token encryption
        if settings.token_encryption_key:
            token_encryption.initialize(settings.token_encryption_key)
            logger.info("Token encryption initialized")
        else:
            logger.warning("TOKEN_ENCRYPTION_KEY not set - tokens will not be encrypted")
        
        # Initialize embedder if available (retry once after 15s in case networking isn't ready yet)
        if EMBEDDINGS_AVAILABLE:
            max_attempts = 2
            for attempt in range(1, max_attempts + 1):
                try:
                    raw_embedder = Embedder(
                        model_name=settings.embedding_model or "all-MiniLM-L6-v2",
                        device=None,  # Auto-detect
                        normalize=True,
                    )
                    cls._embedder = CachedEmbedder(raw_embedder)
                    logger.info(f"Embedder initialized with cache: {cls._embedder}")
                    break
                except Exception as e:
                    if attempt < max_attempts:
                        logger.warning(f"Failed to initialize embedder (attempt {attempt}/{max_attempts}): {e}")
                        logger.info("Retrying in 15 seconds (waiting for network to be ready)...")
                        time.sleep(15)
                    else:
                        logger.warning(f"Failed to initialize embedder after {max_attempts} attempts: {e}")
                        cls._embedder = None
        else:
            logger.info("Embeddings not available - install sentence-transformers for vector support")
        
        # Initialize storage clients
        try:
            cls._neo4j_sync = Neo4jSync()
            logger.info("Neo4j sync client initialized")
        except Exception as e:
            logger.error(f"Failed to initialize Neo4j sync client: {e}")
            cls._neo4j_sync = None
        
        try:
            cls._qdrant_sync = QdrantSync()
            logger.info("Qdrant sync client initialized")
        except Exception as e:
            logger.error(f"Failed to initialize Qdrant sync client: {e}")
            cls._qdrant_sync = None
        
        cls._initialized = True
        logger.info("Service registry initialized successfully")
    
    @classmethod
    def get_embedder(cls) -> Optional[Embedder]:
        """Get the shared embedder instance."""
        if not cls._initialized:
            raise RuntimeError("ServiceRegistry not initialized - call initialize() first")
        return cls._embedder
    
    @classmethod
    def get_neo4j_sync(cls) -> Neo4jSync:
        """Get the shared Neo4j sync client."""
        if not cls._initialized:
            raise RuntimeError("ServiceRegistry not initialized - call initialize() first")
        if cls._neo4j_sync is None:
            raise RuntimeError("Neo4j sync client not available")
        return cls._neo4j_sync
    
    @classmethod
    def get_qdrant_sync(cls) -> QdrantSync:
        """Get the shared Qdrant sync client."""
        if not cls._initialized:
            raise RuntimeError("ServiceRegistry not initialized - call initialize() first")
        if cls._qdrant_sync is None:
            raise RuntimeError("Qdrant sync client not available")
        return cls._qdrant_sync
    
    @classmethod
    def is_initialized(cls) -> bool:
        """Check if the service registry is initialized."""
        return cls._initialized
    
    @classmethod
    def shutdown(cls) -> None:
        """Shutdown all services and release resources."""
        logger.info("Shutting down service registry...")
        
        # Close Neo4j connections
        if cls._neo4j_sync:
            try:
                cls._neo4j_sync.close()
                logger.info("Neo4j sync client closed")
            except Exception as e:
                logger.error(f"Error closing Neo4j sync client: {e}")
        
        # Close Qdrant connections
        if cls._qdrant_sync:
            try:
                cls._qdrant_sync.close()
                logger.info("Qdrant sync client closed")
            except Exception as e:
                logger.error(f"Error closing Qdrant sync client: {e}")
        
        cls._embedder = None
        cls._neo4j_sync = None
        cls._qdrant_sync = None
        cls._initialized = False
        
        logger.info("Service registry shutdown complete")
