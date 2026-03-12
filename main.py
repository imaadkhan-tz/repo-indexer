"""
Main entry point for Taazaa AI Indexer Service.
"""
import cowsay
import uvicorn

from src import settings

if __name__ == "__main__":
    cowsay.tux("Starting Taazaa AI Indexer SVC...")

    uvicorn.run(
        "src.app:app",
        host=settings.host,
        port=settings.port,
        workers=settings.workers,
        reload=False,
    )


