"""
TypeScript configuration reader.

Parses tsconfig.json and jsconfig.json files to extract compiler options
relevant for code analysis, particularly path aliases and base URL settings.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class TsConfig:
    """Parsed tsconfig.json data."""

    base_url: Optional[Path] = None
    paths: Dict[str, List[str]] = field(default_factory=dict)
    strict: bool = False
    jsx: Optional[str] = None
    root_dir: Optional[Path] = None
    out_dir: Optional[Path] = None
    extends: Optional[str] = None
    include: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=list)
    references: List[str] = field(default_factory=list)


class TsConfigReader:
    """
    Reads and parses tsconfig.json files.

    Handles:
    - JSON with comments (common in tsconfig files)
    - Extends inheritance from parent configs
    - Path alias resolution
    - BaseUrl configuration
    """

    # Files to search for (in order of priority)
    CONFIG_FILES = ['tsconfig.json', 'jsconfig.json']

    @classmethod
    def find_and_parse(cls, repo_root: Path) -> Optional[TsConfig]:
        """
        Find and parse tsconfig.json in the repository.

        Args:
            repo_root: Root directory of the repository

        Returns:
            Parsed TsConfig or None if no config found
        """
        for config_name in cls.CONFIG_FILES:
            config_path = repo_root / config_name
            if config_path.exists():
                try:
                    return cls.parse(config_path, repo_root)
                except Exception as e:
                    logger.warning(f"Failed to parse {config_path}: {e}")
                    continue

        return None

    @classmethod
    def parse(cls, config_path: Path, repo_root: Path) -> TsConfig:
        """
        Parse a tsconfig.json file.

        Args:
            config_path: Path to the tsconfig.json file
            repo_root: Root directory of the repository

        Returns:
            Parsed TsConfig object
        """
        with open(config_path, 'r', encoding='utf-8') as f:
            # Handle JSON with comments (common in tsconfig)
            content = cls._strip_comments(f.read())
            data = json.loads(content)

        config = TsConfig()

        # Handle extends (inherit from parent config)
        if 'extends' in data:
            config.extends = data['extends']
            parent_config = cls._resolve_extends(
                data['extends'],
                config_path.parent,
                repo_root
            )
            if parent_config:
                # Merge parent config (child overrides parent)
                config = cls._merge_configs(parent_config, config)

        compiler_options = data.get('compilerOptions', {})

        # Parse baseUrl
        if 'baseUrl' in compiler_options:
            base_url = compiler_options['baseUrl']
            config.base_url = (config_path.parent / base_url).resolve()

        # Parse paths
        if 'paths' in compiler_options:
            config.paths = compiler_options['paths']

        # Parse other useful options
        config.strict = compiler_options.get('strict', False)
        config.jsx = compiler_options.get('jsx')

        if 'rootDir' in compiler_options:
            config.root_dir = (config_path.parent / compiler_options['rootDir']).resolve()

        if 'outDir' in compiler_options:
            config.out_dir = (config_path.parent / compiler_options['outDir']).resolve()

        # Parse include/exclude patterns
        config.include = data.get('include', [])
        config.exclude = data.get('exclude', [])

        # Parse project references
        references = data.get('references', [])
        if references:
            config.references = [
                ref.get('path', '') for ref in references if isinstance(ref, dict) and ref.get('path')
            ]

            # If root tsconfig has references but no paths/baseUrl of its own,
            # try merging compiler options from referenced configs
            if not config.paths and not config.base_url and config.references:
                cls._merge_referenced_configs(config, config_path.parent, repo_root)

        return config

    @classmethod
    def _strip_comments(cls, content: str) -> str:
        """
        Remove JavaScript-style comments from JSON content.

        Handles both single-line (//) and multi-line (/* */) comments
        while preserving string contents (e.g., URLs with //).

        Args:
            content: JSON content possibly containing comments

        Returns:
            JSON content with comments removed
        """
        # Use a tokenizer approach to correctly skip strings
        # This avoids stripping // or /* inside string values
        result = []
        i = 0
        length = len(content)

        while i < length:
            # Handle string literals - skip their contents entirely
            if content[i] == '"':
                result.append(content[i])
                i += 1
                while i < length and content[i] != '"':
                    if content[i] == '\\':
                        result.append(content[i])
                        i += 1
                        if i < length:
                            result.append(content[i])
                            i += 1
                    else:
                        result.append(content[i])
                        i += 1
                if i < length:
                    result.append(content[i])  # closing quote
                    i += 1

            # Handle single-line comments
            elif content[i] == '/' and i + 1 < length and content[i + 1] == '/':
                # Skip until end of line
                while i < length and content[i] != '\n':
                    i += 1

            # Handle multi-line comments
            elif content[i] == '/' and i + 1 < length and content[i + 1] == '*':
                i += 2
                while i + 1 < length and not (content[i] == '*' and content[i + 1] == '/'):
                    i += 1
                i += 2  # skip */

            else:
                result.append(content[i])
                i += 1

        content = ''.join(result)

        # Remove trailing commas before } or ] (also common in tsconfig)
        content = re.sub(r',(\s*[}\]])', r'\1', content)

        return content

    @classmethod
    def _resolve_extends(
        cls,
        extends: str,
        config_dir: Path,
        repo_root: Path
    ) -> Optional[TsConfig]:
        """
        Resolve and parse an extended config file.

        Args:
            extends: The extends value from tsconfig
            config_dir: Directory containing the current config
            repo_root: Root directory of the repository

        Returns:
            Parsed parent TsConfig or None if not resolvable
        """
        if extends.startswith('.'):
            # Relative path
            parent_path = (config_dir / extends).resolve()
            if not parent_path.suffix:
                parent_path = parent_path.with_suffix('.json')
        elif extends.startswith('@') or not extends.startswith('/'):
            # Node module (e.g., @tsconfig/node16, @tsconfig/recommended)
            # Try to find in node_modules
            node_modules_path = repo_root / 'node_modules' / extends
            if node_modules_path.is_dir():
                parent_path = node_modules_path / 'tsconfig.json'
            else:
                # Check if it's a direct file reference in node_modules
                parent_path = repo_root / 'node_modules' / f"{extends}.json"
                if not parent_path.exists():
                    # Can't resolve node_modules config, skip
                    logger.warning(f"Cannot resolve tsconfig extends '{extends}' - inherited config (paths, baseUrl) will be missing")
                    return None
        else:
            # Absolute path (rare but possible)
            parent_path = Path(extends)

        if parent_path.exists():
            try:
                return cls.parse(parent_path, repo_root)
            except Exception as e:
                logger.warning(f"Failed to parse parent config {parent_path}: {e}")
                return None

        logger.debug(f"Parent config not found: {parent_path}")
        return None

    @classmethod
    def _merge_referenced_configs(
        cls,
        config: TsConfig,
        config_dir: Path,
        repo_root: Path
    ) -> None:
        """
        Merge compiler options from referenced tsconfig files into the root config.

        This handles the pattern where the root tsconfig.json only has "references"
        pointing to variant configs (e.g., tsconfig.app.json, tsconfig.node.json)
        that contain the actual compilerOptions.

        Args:
            config: Root TsConfig to merge into (modified in place)
            config_dir: Directory containing the root config
            repo_root: Repository root
        """
        for ref_path_str in config.references:
            ref_path = (config_dir / ref_path_str).resolve()

            # Reference can be a directory (containing tsconfig.json) or a file
            if ref_path.is_dir():
                ref_path = ref_path / 'tsconfig.json'
            elif not ref_path.suffix:
                ref_path = ref_path.with_suffix('.json')

            if not ref_path.exists():
                logger.debug(f"Referenced tsconfig not found: {ref_path}")
                continue

            try:
                ref_config = cls.parse(ref_path, repo_root)
                # Merge paths and baseUrl from referenced config
                if ref_config.paths:
                    config.paths.update(ref_config.paths)
                if ref_config.base_url and not config.base_url:
                    config.base_url = ref_config.base_url
            except Exception as e:
                logger.warning(f"Failed to parse referenced tsconfig {ref_path}: {e}")

    @classmethod
    def _merge_configs(cls, parent: TsConfig, child: TsConfig) -> TsConfig:
        """
        Merge parent and child configs (child overrides parent).

        Args:
            parent: Parent configuration
            child: Child configuration (takes precedence)

        Returns:
            Merged configuration
        """
        merged = TsConfig(
            base_url=child.base_url or parent.base_url,
            paths={**parent.paths, **child.paths},
            strict=child.strict if child.strict else parent.strict,
            jsx=child.jsx or parent.jsx,
            root_dir=child.root_dir or parent.root_dir,
            out_dir=child.out_dir or parent.out_dir,
            include=child.include if child.include else parent.include,
            exclude=child.exclude if child.exclude else parent.exclude,
        )
        return merged
