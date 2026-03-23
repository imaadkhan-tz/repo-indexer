"""Version information for TZ-AI-Indexer-SVC."""

__version__ = "0.3.0"
__version_info__ = (0, 3, 0)

# Version History:
# 0.1.0 - Initial release (multi-language code indexing with Neo4j and Qdrant)
# 0.1.1 - Add secret scanning and redaction for indexed source code
# 0.2.0 - Diff-based incremental re-indexing with embedding cache, file dependency tracking, transitive dependency expansion, Neo4j/Qdrant selective sync, graph integrity validation, and incremental metrics
# 0.2.1 - Fix: correct embedding model name for sentence-transformers v5.x; add retry on embedder init; fix duplicate key error on GitHub repo sync
# 0.2.2 - Fix: widen issue code_snippet column to prevent truncation errors on large code snippets
# 0.3.0 - Scaling: API/worker split, concurrent task processing, Neo4j CREATE optimization, orphaned task recovery, truncation safety nets, Neo4j connection liveness checks, reduced Neo4j/Qdrant payload sizes
