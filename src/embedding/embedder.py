"""
Vector embedding generation for semantic search.

This module provides language-agnostic embedding functionality using
sentence-transformers for generating high-quality code embeddings.
"""

import logging
from pathlib import Path
from typing import Optional, List

try:
    import numpy as np
    import torch
    from sentence_transformers import SentenceTransformer
    EMBEDDINGS_AVAILABLE = True
except ImportError:
    np = None
    torch = None
    SentenceTransformer = None
    EMBEDDINGS_AVAILABLE = False


logger = logging.getLogger(__name__)


class Embedder:
    """
    Vector embedding generator for semantic search.

    Features:
    - Auto device selection (CUDA/CPU)
    - FP16 support for GPU acceleration
    - Normalized embeddings for cosine similarity
    - Batch processing for efficiency
    
    Example:
        embedder = Embedder(model_name="all-MiniLM-L6-v2")
        vector = embedder.embed("def hello_world():\\n    print('hello')")
        vectors = embedder.embed_batch(["code1", "code2", "code3"])
    """

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
        device: Optional[str] = None,
        normalize: bool = True,
        batch_size: int = 128,
    ):
        """
        Initialize the embedder.
        
        Args:
            model_name: Name of the sentence-transformers model to use
            device: Device to run on ('cuda', 'cpu', or None for auto-detect)
            normalize: Whether to normalize embeddings for cosine similarity
            batch_size: Batch size for batch processing
            
        Raises:
            RuntimeError: If sentence-transformers is not installed
        """
        if not EMBEDDINGS_AVAILABLE:
            raise RuntimeError(
                "sentence-transformers not installed. "
                "Install with: pip install sentence-transformers torch"
            )

        self.model_name = model_name
        self.normalize = normalize
        self.batch_size = batch_size

        # Auto-select device
        if device is None:
            device = "cuda" if (torch and torch.cuda.is_available()) else "cpu"
        self.device = device

        # Check for bundled local model first (works offline in Docker/K8s)
        resolved = self._resolve_model_path(model_name)
        logger.info(f"Loading embedding model: {resolved} on {device}")

        try:
            self.model = SentenceTransformer(
                resolved,
                device=device,
                trust_remote_code=False
            )
        except Exception as e:
            logger.error(f"Failed to load model {resolved}: {e}")
            raise

        # Enable FP16 on GPU for faster inference
        if self.device == "cuda" and torch:
            try:
                self.model = self.model.half()
                logger.info("Enabled FP16 for GPU inference")
            except Exception as e:
                logger.warning(f"Failed to enable FP16, using FP32: {e}")

    @staticmethod
    def _resolve_model_path(model_name: str) -> str:
        """Use bundled local model if available, otherwise fall back to HF model name."""
        for base in [Path("models"), Path("/app/models")]:
            local = base / model_name
            if local.is_dir() and (local / "config.json").exists():
                logger.info(f"Using bundled model at {local}")
                return str(local)
        return model_name

    @property
    def dim(self) -> int:
        """
        Get embedding dimension.
        
        Returns:
            Dimension of the embedding vectors
        """
        try:
            return int(self.model.get_sentence_embedding_dimension())
        except Exception:
            return 384  # Default for all-MiniLM-L6-v2

    def embed(self, text: str) -> Optional[np.ndarray]:
        """
        Generate embedding for a single text.

        Args:
            text: Input text to embed (code snippet, docstring, etc.)

        Returns:
            Numpy array of embedding vector, or None if embedding fails
        """
        if not text or not text.strip():
            return None

        try:
            vec = self.model.encode(
                text,
                convert_to_numpy=True,
                normalize_embeddings=self.normalize,
                show_progress_bar=False,
            )
            return vec.astype(np.float32)
        except Exception as e:
            logger.debug(f"Embedding failed for text (len={len(text)}): {e}")
            return None

    def embed_batch(self, texts: List[str]) -> Optional[np.ndarray]:
        """
        Generate embeddings for multiple texts efficiently.

        Args:
            texts: List of texts to embed

        Returns:
            Numpy array of shape (n, dim), or None if embedding fails
        """
        if not texts:
            return None

        # Filter out empty texts
        non_empty_texts = [t for t in texts if t and t.strip()]
        if not non_empty_texts:
            return None

        try:
            vecs = self.model.encode(
                non_empty_texts,
                batch_size=self.batch_size,
                convert_to_numpy=True,
                normalize_embeddings=self.normalize,
                show_progress_bar=False,
            )
            return vecs.astype(np.float32)
        except Exception as e:
            logger.debug(f"Batch embedding failed for {len(texts)} texts: {e}")
            return None

    def __repr__(self) -> str:
        return (
            f"Embedder(model={self.model_name}, device={self.device}, "
            f"dim={self.dim}, normalize={self.normalize})"
        )
