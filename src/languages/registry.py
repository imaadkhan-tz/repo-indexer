"""
Language registry for managing supported languages.

The registry maintains a mapping of file extensions and language names
to their corresponding analyzer classes.
"""

import logging
import threading
from pathlib import Path
from typing import Dict, List, Optional, Type

from .base import BaseLanguageAnalyzer

logger = logging.getLogger(__name__)


class LanguageRegistry:
    """
    Registry for managing language analyzers.
    
    This singleton class maintains mappings between:
    - File extensions and analyzer classes
    - Language names and analyzer classes
    - Language names and file extensions
    
    Usage:
        registry = LanguageRegistry()
        registry.register('python', PythonAnalyzer, ['.py', '.pyx'])
        analyzer_class = registry.get_analyzer_for_extension('.py')
    """

    _instance: Optional['LanguageRegistry'] = None

    def __new__(cls):
        """Ensure singleton pattern."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        """Initialize the registry."""
        if self._initialized:
            return

        self._extension_to_analyzer: Dict[str, Type[BaseLanguageAnalyzer]] = {}
        self._language_to_analyzer: Dict[str, Type[BaseLanguageAnalyzer]] = {}
        self._language_to_extensions: Dict[str, List[str]] = {}
        self._lock = threading.Lock()
        self._initialized = True

    def register(
        self,
        language_name: str,
        analyzer_class: Type[BaseLanguageAnalyzer],
        extensions: List[str]
    ) -> None:
        """
        Register a language analyzer.
        
        Args:
            language_name: Name of the language (e.g., 'python', 'javascript')
            analyzer_class: The analyzer class for this language
            extensions: List of file extensions (e.g., ['.py', '.pyx'])
        """
        language_name = language_name.lower()

        with self._lock:
            # Avoid duplicate registration
            if language_name in self._language_to_analyzer:
                logger.debug(f"Language '{language_name}' already registered, skipping")
                return

            # Register language name to analyzer
            self._language_to_analyzer[language_name] = analyzer_class

            # Register extensions
            self._language_to_extensions[language_name] = extensions

            # Register each extension to analyzer
            for ext in extensions:
                if not ext.startswith('.'):
                    ext = '.' + ext
                self._extension_to_analyzer[ext.lower()] = analyzer_class

        logger.info(f"Registered analyzer for {language_name}: {extensions}")

    def get_analyzer_for_extension(
        self,
        extension: str
    ) -> Optional[Type[BaseLanguageAnalyzer]]:
        """
        Get the analyzer class for a file extension.
        
        Args:
            extension: File extension (e.g., '.py')
        
        Returns:
            Analyzer class if found, None otherwise
        """
        if not extension.startswith('.'):
            extension = '.' + extension
        return self._extension_to_analyzer.get(extension.lower())

    def get_analyzer_for_file(
        self,
        file_path: Path
    ) -> Optional[Type[BaseLanguageAnalyzer]]:
        """
        Get the analyzer class for a file path.
        
        Args:
            file_path: Path to the file
        
        Returns:
            Analyzer class if found, None otherwise
        """
        return self.get_analyzer_for_extension(file_path.suffix)

    def get_analyzer_for_language(
        self,
        language_name: str
    ) -> Optional[Type[BaseLanguageAnalyzer]]:
        """
        Get the analyzer class for a language name.
        
        Args:
            language_name: Name of the language
        
        Returns:
            Analyzer class if found, None otherwise
        """
        return self._language_to_analyzer.get(language_name.lower())

    def get_extensions_for_language(
        self,
        language_name: str
    ) -> List[str]:
        """
        Get file extensions for a language.
        
        Args:
            language_name: Name of the language
        
        Returns:
            List of extensions, empty if language not registered
        """
        return self._language_to_extensions.get(language_name.lower(), [])

    def get_supported_languages(self) -> List[str]:
        """
        Get all supported language names.
        
        Returns:
            List of language names
        """
        return list(self._language_to_analyzer.keys())

    def get_all_extensions(self) -> List[str]:
        """
        Get all supported file extensions.
        
        Returns:
            List of file extensions
        """
        return list(self._extension_to_analyzer.keys())

    def is_language_supported(self, language_name: str) -> bool:
        """Check if a language is supported."""
        return language_name.lower() in self._language_to_analyzer

    def is_extension_supported(self, extension: str) -> bool:
        """Check if a file extension is supported."""
        if not extension.startswith('.'):
            extension = '.' + extension
        return extension.lower() in self._extension_to_analyzer

    def clear(self) -> None:
        """Clear all registrations. Useful for testing."""
        self._extension_to_analyzer.clear()
        self._language_to_analyzer.clear()
        self._language_to_extensions.clear()


# Global registry instance
_registry: Optional[LanguageRegistry] = None


def get_registry() -> LanguageRegistry:
    """
    Get the global language registry.
    
    Returns:
        The singleton LanguageRegistry instance
    """
    global _registry
    if _registry is None:
        _registry = LanguageRegistry()
        _initialize_default_languages()
    return _registry


def register_language(
    language_name: str,
    analyzer_class: Type[BaseLanguageAnalyzer],
    extensions: List[str]
) -> None:
    """Convenience wrapper to register a language analyzer."""
    registry = get_registry()
    registry.register(language_name, analyzer_class, extensions)


def _initialize_default_languages() -> None:
    """Register default language analyzers."""
    # Import here to avoid circular imports
    try:
        from .python import PythonAnalyzer
        _registry.register('python', PythonAnalyzer, ['.py', '.pyx', '.pyi'])
    except ImportError:
        logger.warning("Python analyzer not available")

    try:
        from .typescript import TypeScriptAnalyzer
        _registry.register('typescript', TypeScriptAnalyzer, ['.ts', '.tsx', '.mts', '.cts'])
        _registry.register('javascript', TypeScriptAnalyzer, ['.js', '.jsx', '.mjs', '.cjs'])
    except ImportError:
        logger.debug("TypeScript analyzer not available")

    try:
        from .csharp import CSharpAnalyzer
        _registry.register('csharp', CSharpAnalyzer, ['.cs'])
    except ImportError:
        logger.debug("C# analyzer not available")

    try:
        from .java import JavaAnalyzer
        _registry.register('java', JavaAnalyzer, ['.java'])
    except ImportError:
        logger.warning(
            "Java analyzer not available - tree-sitter-language-pack may be missing the Java grammar."
            "Java files will not be indexed."
        )
