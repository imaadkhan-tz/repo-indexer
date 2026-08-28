"""
Main entry point for repo-indexer.
"""
import cowsay
import uvicorn

from src import settings

if __name__ == "__main__":
    cowsay.tux("Starting repo-indexer...")

    uvicorn.run(
        "src.app:app",
        host=settings.host,
        port=settings.port,
        workers=settings.workers,
        reload=False,
    )


