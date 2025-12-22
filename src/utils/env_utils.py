"""
Environment utilities for loading appropriate .env files.
"""
import os
from pathlib import Path


class EnvUtils:
    """
    Utility class for environment-related operations.
    """

    @staticmethod
    def get_env_file_path():
        environment = os.getenv('APP_PROFILE', 'local')
        dotenv_path = f'.env.{environment}'
        return dotenv_path
