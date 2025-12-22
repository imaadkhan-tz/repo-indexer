"""
Python-specific utility functions.

Helper functions for Python AST analysis and module path resolution.
"""

from pathlib import Path
from typing import List


def is_package_dir(p: Path) -> bool:
    """
    Check if directory is a Python package.
    
    Args:
        p: Path to check
        
    Returns:
        True if directory contains __init__.py
    """
    return p.is_dir() and (p / "__init__.py").exists()


def rel_module_name(repo_root: Path, file_path: Path) -> str:
    """
    Infer module path like pkg.sub.mod from repo_root.
    
    Walks up the directory tree to find package boundaries and constructs
    the full module name.
    
    Args:
        repo_root: Root directory of the repository
        file_path: Path to the Python file
        
    Returns:
        Qualified module name (e.g., "package.submodule.file")
        
    Example:
        >>> repo_root = Path("/repo")
        >>> file_path = Path("/repo/src/core/utils.py")
        >>> rel_module_name(repo_root, file_path)
        'src.core.utils'
    """
    chain: List[str] = []
    base = repo_root

    try:
        rel_parts = file_path.parent.relative_to(repo_root).parts
    except ValueError:
        return file_path.stem

    for part in rel_parts:
        base = base / part
        if is_package_dir(base):
            chain.append(part)
        else:
            chain = []

    # __init__.py represents the package itself, so use accumulated package chain
    if file_path.name == "__init__.py":
        parts = chain
    else:
        parts = chain + [file_path.stem]

    return ".".join(parts) if parts else file_path.stem
