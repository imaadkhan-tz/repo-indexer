"""
Core utility functions.
"""

import hashlib
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def sha1_text(text: str) -> str:
    """
    Generate SHA1 hash of text.
    
    Args:
        text: Text to hash
        
    Returns:
        SHA1 hex digest
    """
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def read_file_content(file_path: Path) -> Optional[str]:
    """
    Read file content with proper encoding handling.
    
    Args:
        file_path: Path to the file
        
    Returns:
        File content as string, or None if read fails
    """
    encodings = ["utf-8", "latin-1", "cp1252"]
    
    for encoding in encodings:
        try:
            return file_path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
        except Exception as e:
            logger.warning(f"Failed to read {file_path}: {e}")
            return None
    
    logger.warning(f"Could not decode {file_path} with any known encoding")
    return None
