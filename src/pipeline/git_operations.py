"""
Git operations for cloning and managing repositories.
"""
import asyncio
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from ..utils.settings import settings

logger = logging.getLogger(__name__)


class GitOperations:
    """
    Handles git repository operations.
    
    Provides async wrappers around git commands for
    cloning repositories with proper error handling.
    """
    
    def __init__(self, temp_dir: Optional[Path] = None):
        """
        Initialize git operations.
        
        Args:
            temp_dir: Directory for cloning repos
        """
        self.temp_dir = temp_dir or settings.git_clone_path
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = settings.git_clone_timeout_seconds
    
    async def clone_repository(
        self,
        repo_url: str,
        branch: Optional[str] = None,
        github_token: Optional[str] = None,
        task_id: Optional[str] = None,
    ) -> Path:
        """
        Clone a git repository.
        
        Args:
            repo_url: Repository URL
            branch: Branch to clone (optional)
            github_token: GitHub token for private repos
            task_id: Task ID for unique directory naming
            
        Returns:
            Path to cloned repository
            
        Raises:
            RuntimeError: If cloning fails
        """
        # Extract repo name from URL
        repo_name = self._extract_repo_name(repo_url)
        
        # Create unique clone directory
        clone_dir_name = f"{repo_name}_{task_id}" if task_id else repo_name
        clone_path = self.temp_dir / clone_dir_name
        
        # Remove if exists
        if clone_path.exists():
            logger.warning(f"Removing existing clone directory: {clone_path}")
            shutil.rmtree(clone_path)
        
        # Prepare clone URL with authentication if needed
        clone_url = self._prepare_authenticated_url(repo_url, github_token)
        
        # Build clone command
        cmd = ["git", "clone", "--depth", "1"]
        if branch:
            cmd.extend(["--branch", branch])
        cmd.extend([clone_url, str(clone_path)])
        
        # Run clone in executor to avoid blocking
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(
                None,
                lambda: self._run_git_command(cmd)
            )
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"Git clone failed: {e.stderr or e.stdout or str(e)}")
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"Git clone timed out after {self.timeout} seconds")
        
        logger.info(f"Repository cloned to: {clone_path}")
        return clone_path
    
    def _run_git_command(self, cmd: list) -> subprocess.CompletedProcess:
        """Run a git command synchronously."""
        # Hide credentials from logs
        safe_cmd = [c if "://" not in c else "[REDACTED_URL]" for c in cmd]
        logger.debug(f"Running: {' '.join(safe_cmd)}")
        
        env = os.environ.copy()
        # Disable git credential helpers that might prompt
        env["GIT_TERMINAL_PROMPT"] = "0"
        
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            env=env,
            check=True,
        )
        return result
    
    def _extract_repo_name(self, repo_url: str) -> str:
        """Extract repository name from URL."""
        # Handle SSH format (git@github.com:user/repo.git)
        if repo_url.startswith("git@"):
            path = repo_url.split(":")[-1]
            return path.replace(".git", "").replace("/", "_")
        
        # Handle HTTPS format
        parsed = urlparse(repo_url)
        path = parsed.path.strip("/")
        return path.replace(".git", "").replace("/", "_")
    
    def _prepare_authenticated_url(
        self,
        repo_url: str,
        github_token: Optional[str] = None
    ) -> str:
        """Prepare URL with authentication if token provided."""
        if not github_token:
            return repo_url
        
        # Only modify HTTPS URLs
        if not repo_url.startswith("https://"):
            return repo_url
        
        parsed = urlparse(repo_url)
        
        # Insert token into URL
        # Format: https://x-access-token:TOKEN@github.com/user/repo.git
        authenticated_url = f"https://x-access-token:{github_token}@{parsed.netloc}{parsed.path}"
        
        return authenticated_url
    
    async def get_commit_hash(self, repo_path: Path) -> Optional[str]:
        """Get the HEAD commit hash of a cloned repository."""
        try:
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    cwd=str(repo_path),
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            )
            if result.returncode == 0:
                return result.stdout.strip()
            return None
        except Exception as e:
            logger.warning(f"Failed to get commit hash: {e}")
            return None

    async def cleanup(self, clone_path: Path) -> None:
        """
        Remove a cloned repository.
        
        Args:
            clone_path: Path to the cloned repository
        """
        if clone_path.exists():
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(
                None,
                lambda: shutil.rmtree(clone_path, ignore_errors=True)
            )
            logger.info(f"Cleaned up: {clone_path}")
