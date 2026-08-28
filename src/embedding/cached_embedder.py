"""
Cache-aware embedder wrapper.

Wraps the Embedder with a PostgreSQL-backed cache to avoid re-computing
embeddings for unchanged content across incremental indexing runs.
"""
import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional, List, Dict

import numpy as np

from sqlmodel import select
from sqlalchemy.exc import IntegrityError

from .embedder import Embedder
from ..db.context import DbContext
from ..entities.embedding_cache import EmbeddingCacheEntry

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class CachedEmbedder:
    """
    Wraps the Embedder with a PostgreSQL-backed cache.

    Exposes the same ``embed()`` interface as ``Embedder`` so it can be used
    as a drop-in replacement in language analyzers.
    """

    def __init__(self, embedder: Embedder):
        import threading
        self.embedder = embedder
        self.model_name = embedder.model_name
        self._stats: Dict[str, int] = {"hits": 0, "misses": 0}
        self._stats_lock = threading.Lock()

        # Capture the running event loop at construction time (during async app
        # startup) so that worker-thread cache calls can be submitted back to
        # the main loop via run_coroutine_threadsafe, avoiding the
        # "Future attached to a different loop" asyncpg error.
        import asyncio as _asyncio
        try:
            self._main_loop = _asyncio.get_running_loop()
        except RuntimeError:
            self._main_loop = None

    @property
    def dim(self) -> int:
        return self.embedder.dim

    def embed(self, text: str):
        """
        Synchronous embed with cache lookup.

        Because the language analyzers call ``embedder.embed(text)``
        synchronously, the cache check also runs synchronously via
        run_coroutine_threadsafe back to the main event loop.
        """
        if not text or not text.strip():
            return None

        content_hash = hashlib.sha256(text.encode()).hexdigest()

        # Try cache (sync)
        cached = self._get_cached_sync(content_hash)
        if cached is not None:
            with self._stats_lock:
                self._stats["hits"] += 1
            return np.array(cached, dtype=np.float32)

        # Cache miss — compute embedding
        with self._stats_lock:
            self._stats["misses"] += 1
        vec = self.embedder.embed(text)
        if vec is None:
            return None

        embedding_list = vec.tolist()

        # Store in cache (fire-and-forget, sync)
        self._store_cached_sync(content_hash, embedding_list, len(embedding_list))

        return vec  # return original ndarray for compatibility

    def embed_batch(self, texts: List[str]):
        """Batch embed — delegates to underlying embedder (no caching for batch)."""
        return self.embedder.embed_batch(texts)

    def _get_cached_sync(self, content_hash: str) -> Optional[List[float]]:
        """Synchronous cache lookup."""
        import asyncio

        async def _lookup():
            async with DbContext.get_session_async() as session:
                query = select(EmbeddingCacheEntry).where(
                    EmbeddingCacheEntry.content_hash == content_hash,
                    EmbeddingCacheEntry.model_name == self.model_name,
                )
                result = await session.exec(query)
                entry = result.one_or_none()
                if entry:
                    entry.hit_count += 1
                    entry.last_accessed_at = _utcnow()
                    session.add(entry)
                    await session.commit()
                    return entry.embedding
                return None

        if self._main_loop and self._main_loop.is_running():
            future = asyncio.run_coroutine_threadsafe(_lookup(), self._main_loop)
            return future.result(timeout=30)
        else:
            return asyncio.run(_lookup())

    def _store_cached_sync(
        self,
        content_hash: str,
        embedding: List[float],
        dim: int,
    ) -> None:
        """Synchronous cache store."""
        import asyncio

        async def _store():
            async with DbContext.get_session_async() as session:
                entry = EmbeddingCacheEntry(
                    content_hash=content_hash,
                    model_name=self.model_name,
                    dim=dim,
                    embedding=embedding,
                    hit_count=0,
                    last_accessed_at=_utcnow(),
                )
                session.add(entry)
                try:
                    await session.commit()
                except IntegrityError:
                    await session.rollback()

        if self._main_loop and self._main_loop.is_running():
            future = asyncio.run_coroutine_threadsafe(_store(), self._main_loop)
            try:
                future.result(timeout=30)
            except Exception:
                pass  # Cache store failures are non-fatal
        else:
            try:
                asyncio.run(_store())
            except Exception:
                pass

    async def embed_batch_cached(self, texts: List[str]) -> List[Optional[np.ndarray]]:
        """
        Batch embed with cache support.

        1. Hash all texts
        2. Single bulk SELECT for cached embeddings
        3. Compute missing embeddings via model.embed_batch()
        4. Single bulk INSERT for new cache entries
        5. Return all embeddings in order

        This replaces thousands of individual embed() calls with 2 DB queries.
        Not yet integrated into the parsing pipeline (requires decoupling
        embedding from AST traversal). Available for future use.
        """
        if not texts:
            return []

        # Step 1: Hash all texts
        hashes = []
        for text in texts:
            if text and text.strip():
                hashes.append(hashlib.sha256(text.encode()).hexdigest())
            else:
                hashes.append(None)

        # Step 2: Bulk cache lookup
        non_null_hashes = [h for h in hashes if h is not None]
        cached_map = await self._bulk_get_cached(non_null_hashes)

        # Step 3: Identify misses and compute
        miss_indices = []
        miss_texts = []
        for i, (text, h) in enumerate(zip(texts, hashes)):
            if h is None:
                continue
            if h not in cached_map:
                miss_indices.append(i)
                miss_texts.append(text)

        with self._stats_lock:
            self._stats["hits"] += len(cached_map)
            self._stats["misses"] += len(miss_texts)

        # Compute embeddings for misses
        new_embeddings: Dict[str, np.ndarray] = {}
        if miss_texts:
            vecs = self.embedder.embed_batch(miss_texts)
            if vecs is not None:
                store_entries = []
                for idx, vec in zip(miss_indices, vecs):
                    h = hashes[idx]
                    new_embeddings[h] = vec
                    store_entries.append((h, vec.tolist(), len(vec)))

                # Step 4: Bulk store new cache entries
                await self._bulk_store_cached(store_entries)

        # Step 5: Assemble results in original order
        results: List[Optional[np.ndarray]] = []
        for i, (text, h) in enumerate(zip(texts, hashes)):
            if h is None:
                results.append(None)
            elif h in cached_map:
                results.append(np.array(cached_map[h], dtype=np.float32))
            elif h in new_embeddings:
                results.append(new_embeddings[h])
            else:
                results.append(None)

        return results

    async def _bulk_get_cached(self, content_hashes: List[str]) -> Dict[str, List[float]]:
        """Bulk cache lookup — single SELECT ... WHERE content_hash IN (...)."""
        if not content_hashes:
            return {}

        async with DbContext.get_session_async() as session:
            query = select(EmbeddingCacheEntry).where(
                EmbeddingCacheEntry.content_hash.in_(content_hashes),
                EmbeddingCacheEntry.model_name == self.model_name,
            )
            result = await session.exec(query)
            entries = list(result.all())

            # Update hit counts in bulk
            for entry in entries:
                entry.hit_count += 1
                entry.last_accessed_at = _utcnow()
                session.add(entry)
            await session.commit()

            return {entry.content_hash: entry.embedding for entry in entries}

    async def _bulk_store_cached(self, entries: List[tuple]) -> None:
        """Bulk store cache entries — single INSERT."""
        if not entries:
            return

        async with DbContext.get_session_async() as session:
            for content_hash, embedding, dim in entries:
                entry = EmbeddingCacheEntry(
                    content_hash=content_hash,
                    model_name=self.model_name,
                    dim=dim,
                    embedding=embedding,
                    hit_count=0,
                    last_accessed_at=_utcnow(),
                )
                session.add(entry)
            try:
                await session.commit()
            except IntegrityError:
                # Some entries may already exist (race with another task)
                await session.rollback()
                # Fall back to individual inserts for conflict handling
                for content_hash, embedding, dim in entries:
                    self._store_cached_sync(content_hash, embedding, dim)

    def get_stats(self) -> Dict[str, int]:
        return dict(self._stats)

    def __repr__(self) -> str:
        return (
            f"CachedEmbedder(model={self.model_name}, "
            f"hits={self._stats['hits']}, misses={self._stats['misses']})"
        )
