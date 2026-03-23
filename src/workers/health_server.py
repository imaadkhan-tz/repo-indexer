"""
Minimal health server for the standalone worker container.

Runs alongside IndexingWorker on a separate port (default 8082).
Reports unhealthy if the worker hasn't polled recently.
Uses stdlib asyncio — no external dependencies required.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)


class WorkerHealthServer:
    """Lightweight HTTP health server for container orchestration probes."""

    def __init__(self, worker, port: int = 8082):
        """
        Args:
            worker: IndexingWorker instance to monitor
            port: HTTP port for health endpoint
        """
        self.worker = worker
        self.port = port
        self._last_poll_time: Optional[datetime] = None
        self._server = None

    def record_poll(self):
        """Called by the worker after each poll cycle to update heartbeat."""
        self._last_poll_time = datetime.now(timezone.utc)

    async def _handle_request(self, reader, writer):
        """Handle incoming HTTP request."""
        try:
            # Read request line
            request_line = await reader.readline()
            # Drain remaining headers
            while True:
                line = await reader.readline()
                if line == b"\r\n" or line == b"" or line == b"\n":
                    break

            # Only respond to GET /health
            path = request_line.decode().split(" ")[1] if request_line else "/"

            if path == "/health":
                body, status_code = self._build_health_response()
            else:
                body = json.dumps({"error": "Not found"})
                status_code = 404

            response = (
                f"HTTP/1.1 {status_code} OK\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"\r\n"
                f"{body}"
            )
            writer.write(response.encode())
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    def _build_health_response(self) -> tuple:
        """Build health check JSON response. Returns (body_str, status_code)."""
        if self._last_poll_time is None:
            body = {
                "status": "starting",
                "running": self.worker.is_running,
            }
            return json.dumps(body), 200

        staleness = (datetime.now(timezone.utc) - self._last_poll_time).total_seconds()
        max_staleness = self.worker.poll_interval * 3

        if staleness > max_staleness:
            body = {
                "status": "unhealthy",
                "reason": "stale",
                "last_poll_seconds_ago": round(staleness, 1),
                "threshold_seconds": max_staleness,
            }
            return json.dumps(body), 503

        body = {
            "status": "healthy",
            "running": self.worker.is_running,
            "current_task": self.worker.current_task,
            "last_poll_seconds_ago": round(staleness, 1),
        }
        return json.dumps(body), 200

    async def start(self):
        """Start the health server."""
        import asyncio
        self._server = await asyncio.start_server(
            self._handle_request, "0.0.0.0", self.port
        )
        logger.info(f"Worker health server started on port {self.port}")

    async def stop(self):
        """Stop the health server."""
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            logger.info("Worker health server stopped")
