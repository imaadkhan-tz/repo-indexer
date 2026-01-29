"""
GitHub API Client - handles all interactions with GitHub REST API.
"""
import logging
from datetime import datetime
from typing import List, Optional, Dict, Any

import httpx

from ..utils.settings import settings

logger = logging.getLogger(__name__)


class GitHubAPIError(Exception):
    """Custom exception for GitHub API errors."""

    def __init__(
        self,
        message: str,
        status_code: int,
        response: Optional[dict] = None
    ):
        self.message = message
        self.status_code = status_code
        self.response = response
        super().__init__(self.message)


class GitHubRateLimitError(GitHubAPIError):
    """Raised when GitHub rate limit is exceeded."""

    def __init__(self, reset_at: datetime):
        self.reset_at = reset_at
        super().__init__(
            f"GitHub rate limit exceeded. Resets at {reset_at}",
            status_code=403
        )


class GitHubAPIClient:
    """
    Async client for GitHub REST API.

    Usage:
        async with GitHubAPIClient(token) as client:
            user = await client.get_authenticated_user()
            orgs = await client.list_user_organizations()
    """

    def __init__(self, token: str):
        """
        Initialize GitHub API client.

        Args:
            token: GitHub Personal Access Token
        """
        self.token = token
        self.base_url = settings.github_api_base_url
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        """Enter async context - create HTTP client."""
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"
            },
            timeout=settings.github_api_timeout_seconds,
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Exit async context - close HTTP client."""
        if self._client:
            await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Make an authenticated request to GitHub API.

        Args:
            method: HTTP method
            path: API path (without base URL)
            params: Query parameters
            json: JSON body

        Returns:
            Response JSON

        Raises:
            GitHubAPIError: For API errors
            GitHubRateLimitError: When rate limit exceeded
        """
        if not self._client:
            raise RuntimeError("Client not initialized. Use 'async with' context manager.")

        try:
            response = await self._client.request(
                method=method,
                url=path,
                params=params,
                json=json,
            )

            # Check rate limit
            remaining = response.headers.get("X-RateLimit-Remaining")
            if remaining and int(remaining) == 0:
                reset_timestamp = int(response.headers.get("X-RateLimit-Reset", 0))
                reset_at = datetime.fromtimestamp(reset_timestamp)
                raise GitHubRateLimitError(reset_at)

            # Handle errors
            if response.status_code == 401:
                raise GitHubAPIError(
                    "Invalid or expired GitHub token",
                    status_code=401,
                    response=response.json() if response.content else None
                )
            elif response.status_code == 403:
                error_data = response.json() if response.content else {}
                raise GitHubAPIError(
                    error_data.get("message", "Access forbidden"),
                    status_code=403,
                    response=error_data
                )
            elif response.status_code == 404:
                raise GitHubAPIError(
                    "Resource not found",
                    status_code=404,
                    response=response.json() if response.content else None
                )
            elif response.status_code >= 400:
                error_data = response.json() if response.content else {}
                raise GitHubAPIError(
                    error_data.get("message", f"GitHub API error: {response.status_code}"),
                    status_code=response.status_code,
                    response=error_data
                )

            # Return JSON for successful responses
            if response.content:
                return response.json()
            return {}

        except httpx.TimeoutException:
            raise GitHubAPIError("GitHub API request timed out", status_code=408)
        except httpx.RequestError as e:
            raise GitHubAPIError(f"GitHub API request failed: {str(e)}", status_code=500)

    async def _paginate(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        per_page: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        Paginate through all results from a GitHub API endpoint.

        Args:
            path: API path
            params: Additional query parameters
            per_page: Items per page (max 100)

        Returns:
            List of all items across all pages
        """
        all_items = []
        page = 1
        params = params or {}
        params["per_page"] = per_page

        while True:
            params["page"] = page
            items = await self._request("GET", path, params=params)

            if not items:
                break

            all_items.extend(items)

            # Check if we've received fewer items than requested (last page)
            if len(items) < per_page:
                break

            page += 1

        return all_items

    async def validate_token(self) -> Dict[str, Any]:
        """
        Validate token and return authenticated user info.

        Returns:
            User info dict with: login, id, name, avatar_url, etc.

        Raises:
            GitHubAPIError: If token is invalid
        """
        return await self._request("GET", "/user")

    async def get_authenticated_user(self) -> Dict[str, Any]:
        """
        Get authenticated user information.

        Returns:
            User info dict
        """
        return await self._request("GET", "/user")

    async def list_user_organizations(self) -> List[Dict[str, Any]]:
        """
        List organizations the authenticated user belongs to.

        Returns:
            List of org info dicts with: id, login, description, avatar_url, etc.
        """
        return await self._paginate("/user/orgs")

    async def get_organization(self, org: str) -> Dict[str, Any]:
        """
        Get organization details.

        Args:
            org: Organization login name

        Returns:
            Organization info dict
        """
        return await self._request("GET", f"/orgs/{org}")

    async def list_organization_repositories(
        self,
        org: str,
        per_page: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        List all repositories in an organization.

        Args:
            org: Organization login name
            per_page: Items per page

        Returns:
            List of repository info dicts
        """
        return await self._paginate(
            f"/orgs/{org}/repos",
            params={"type": "all", "sort": "updated", "direction": "desc"},
            per_page=per_page,
        )

    async def list_user_repositories(
        self,
        username: Optional[str] = None,
        per_page: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        List repositories for a user.

        If username is None, lists authenticated user's repos.

        Args:
            username: GitHub username (None for authenticated user)
            per_page: Items per page

        Returns:
            List of repository info dicts
        """
        if username:
            path = f"/users/{username}/repos"
            params = {"type": "owner", "sort": "updated", "direction": "desc"}
        else:
            path = "/user/repos"
            params = {"visibility": "all", "affiliation": "owner", "sort": "updated", "direction": "desc"}

        return await self._paginate(path, params=params, per_page=per_page)

    async def get_repository(self, owner: str, repo: str) -> Dict[str, Any]:
        """
        Get repository details.

        Args:
            owner: Repository owner (user or org)
            repo: Repository name

        Returns:
            Repository info dict
        """
        return await self._request("GET", f"/repos/{owner}/{repo}")

    async def list_branches(
        self,
        owner: str,
        repo: str,
        per_page: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        List branches for a repository.

        Args:
            owner: Repository owner
            repo: Repository name
            per_page: Items per page

        Returns:
            List of branch info dicts with: name, commit, protected
        """
        return await self._paginate(
            f"/repos/{owner}/{repo}/branches",
            per_page=per_page,
        )

    async def get_rate_limit(self) -> Dict[str, Any]:
        """
        Get current rate limit status.

        Returns:
            Rate limit info dict with: limit, remaining, reset, used
        """
        return await self._request("GET", "/rate_limit")

    @staticmethod
    def extract_repo_metadata(repo_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract relevant metadata from GitHub API repository response.

        Args:
            repo_data: Raw repository data from GitHub API

        Returns:
            Standardized dict with repository metadata
        """
        return {
            "github_id": repo_data.get("id"),
            "name": repo_data.get("name"),
            "full_name": repo_data.get("full_name"),
            "url": repo_data.get("clone_url"),
            "html_url": repo_data.get("html_url"),
            "description": repo_data.get("description"),
            "default_branch": repo_data.get("default_branch", "main"),
            "is_private": repo_data.get("private", False),
            "is_fork": repo_data.get("fork", False),
            "is_archived": repo_data.get("archived", False),
            "language": repo_data.get("language"),
            "stars_count": repo_data.get("stargazers_count", 0),
            "forks_count": repo_data.get("forks_count", 0),
            "github_updated_at": repo_data.get("updated_at"),
            "github_pushed_at": repo_data.get("pushed_at"),
        }

    @staticmethod
    def extract_branch_info(
        branch_data: Dict[str, Any],
        default_branch: str
    ) -> Dict[str, Any]:
        """
        Extract branch info from GitHub API response.

        Args:
            branch_data: Raw branch data from GitHub API
            default_branch: Default branch name for comparison

        Returns:
            Standardized branch info dict
        """
        commit = branch_data.get("commit", {})
        return {
            "name": branch_data.get("name"),
            "is_default": branch_data.get("name") == default_branch,
            "last_commit_sha": commit.get("sha"),
            "is_protected": branch_data.get("protected", False),
        }
