"""
HTTP client for TZ-AI-Agent-SVC integration.
"""
import logging
import asyncio
from uuid import UUID
from typing import Optional, Dict, Any

import httpx

from ..utils.settings import settings

logger = logging.getLogger(__name__)


class AgentServiceClient:
    """
    Client for triggering agents analysis in the Agent Service.
    """
    
    def __init__(self):
        self.base_url = settings.agent_service_url.rstrip("/")
        self.timeout = settings.agent_service_timeout
        self.enabled = settings.agent_service_enabled
        self.max_retries = 3
        self.retry_delays = [1, 2, 4]
    
    async def trigger_agents_analysis(
        self,
        task_id: UUID,
        user_id: str,
        repo_namespace: str
    ) -> Optional[Dict[str, Any]]:
        """
        Trigger agents analysis in the Agent Service.
        
        Args:
            task_id: Indexing task UUID
            user_id: User ID (will be validated as UUID)
            repo_namespace: Repository namespace (e.g., "owner/repo")
        
        Returns:
            Response dict from agent service, or None if failed
        
        Raises:
            ValueError: If user_id is not a valid UUID format
        """
        if not self.enabled:
            logger.info("Agent service integration is disabled")
            return None
        
        # Validate user_id as UUID
        try:
            user_id_uuid = UUID(user_id)
        except ValueError as e:
            logger.error(f"Invalid UUID format for user_id: {user_id}")
            raise ValueError(f"user_id must be a valid UUID: {e}")
        
        # Prepare payload
        payload = {
            "task_id": str(task_id),
            "user_id": str(user_id_uuid),
            "repo_namespace": repo_namespace
        }
        
        url = f"{self.base_url}/api/v1/analysis/runs"
        
        # Retry loop
        for attempt in range(self.max_retries):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(url, json=payload)
                    
                    # Success
                    if response.status_code in [200, 202]:
                        result = response.json()
                        logger.info(
                            f"Analysis triggered successfully for task {task_id}: "
                            f"run_id={result.get('id')}, status={result.get('status')}"
                        )
                        return result
                    
                    # Client error (4xx) - don't retry
                    elif 400 <= response.status_code < 500:
                        logger.warning(
                            f"Failed to trigger analysis (client error): "
                            f"status={response.status_code}, response={response.text}"
                        )
                        return None
                    
                    # Server error (5xx) - retry
                    else:
                        logger.warning(
                            f"Agent service error (attempt {attempt + 1}/{self.max_retries}): "
                            f"status={response.status_code}"
                        )
                        if attempt < self.max_retries - 1:
                            await asyncio.sleep(self.retry_delays[attempt])
                            continue
                        else:
                            logger.error(f"Failed to trigger analysis after {self.max_retries} attempts")
                            return None
            
            except (httpx.ConnectError, httpx.TimeoutException) as e:
                # Network error - retry
                logger.warning(
                    f"Network error triggering analysis (attempt {attempt + 1}/{self.max_retries}): {e}"
                )
                if attempt < self.max_retries - 1:
                    await asyncio.sleep(self.retry_delays[attempt])
                    continue
                else:
                    logger.error(f"Failed to trigger analysis after {self.max_retries} network attempts")
                    return None
            
            except Exception as e:
                # Unexpected error - log and return
                logger.exception(f"Unexpected error triggering analysis: {e}")
                return None
        
        return None


agent_service_client = AgentServiceClient()
