"""
Services package.
"""
from .indexing_task_service import IndexingTaskService

# Singleton instance
indexing_task_service = IndexingTaskService()

__all__ = ["indexing_task_service", "IndexingTaskService"]
