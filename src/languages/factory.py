"""
Factory classes for creating analyzers and detectors.

Factories provide a centralized way to instantiate language-specific
components based on configuration or file types.
"""

import logging
from pathlib import Path
from typing import List, Optional

from .base import BaseLanguageAnalyzer, BaseIssueDetector
from .registry import get_registry

logger = logging.getLogger(__name__)


class AnalyzerFactory:
    """
    Factory for creating language-specific analyzers.
    
    The factory uses the language registry to determine which analyzer
    to instantiate based on file extension or language name.
    """

    @staticmethod
    def create_for_file(
        repo_root: Path,
        file_path: Path,
        source: str,
        detect_issues: bool = False,
        issue_detectors: Optional[List[BaseIssueDetector]] = None,
        **kwargs,
    ) -> Optional[BaseLanguageAnalyzer]:
        """
        Create an analyzer for a specific file.

        Args:
            repo_root: Root directory of the repository
            file_path: Path to the file to analyze
            source: Source code content
            detect_issues: Whether to enable issue detection
            issue_detectors: Optional list of issue detectors to use
            **kwargs: Additional keyword arguments passed to the analyzer
                      (e.g., tsconfig, package_json for TypeScript analyzer)

        Returns:
            Analyzer instance if language is supported, None otherwise
        """
        registry = get_registry()
        analyzer_class = registry.get_analyzer_for_file(file_path)

        if analyzer_class is None:
            return None

        # Create the analyzer instance
        try:
            return analyzer_class(
                repo_root=repo_root,
                file_path=file_path,
                source=source,
                detect_issues=detect_issues,
                issue_detectors=issue_detectors,
                **kwargs,
            )
        except TypeError:
            # Fallback for analyzers without issue_detectors or extra parameters
            try:
                return analyzer_class(
                    repo_root=repo_root,
                    file_path=file_path,
                    source=source,
                    detect_issues=detect_issues,
                    **kwargs,
                )
            except TypeError:
                return analyzer_class(
                    repo_root=repo_root,
                    file_path=file_path,
                    source=source,
                    detect_issues=detect_issues,
                )

    @staticmethod
    def create_for_language(
        language_name: str,
        repo_root: Path,
        file_path: Path,
        source: str,
        detect_issues: bool = False,
        issue_detectors: Optional[List[BaseIssueDetector]] = None
    ) -> Optional[BaseLanguageAnalyzer]:
        """
        Create an analyzer for a specific language.
        
        Args:
            language_name: Name of the programming language
            repo_root: Root directory of the repository
            file_path: Path to the file to analyze
            source: Source code content
            detect_issues: Whether to enable issue detection
            issue_detectors: Optional list of issue detectors to use
        
        Returns:
            Analyzer instance if language is supported, None otherwise
        """
        registry = get_registry()
        analyzer_class = registry.get_analyzer_for_language(language_name)

        if analyzer_class is None:
            return None

        try:
            return analyzer_class(
                repo_root=repo_root,
                file_path=file_path,
                source=source,
                detect_issues=detect_issues,
                issue_detectors=issue_detectors
            )
        except TypeError:
            return analyzer_class(
                repo_root=repo_root,
                file_path=file_path,
                source=source,
                detect_issues=detect_issues
            )

    @staticmethod
    def is_file_supported(file_path: Path) -> bool:
        """Check if a file type is supported for analysis."""
        registry = get_registry()
        return registry.is_extension_supported(file_path.suffix)

    @staticmethod
    def get_language_for_file(file_path: Path) -> Optional[str]:
        """Get the language name for a file."""
        registry = get_registry()
        for lang in registry.get_supported_languages():
            extensions = registry.get_extensions_for_language(lang)
            if file_path.suffix.lower() in extensions:
                return lang
        return None


class DetectorFactory:
    """
    Factory for creating and managing issue detectors.
    """

    _detectors: List[BaseIssueDetector] = []

    @classmethod
    def register_detector(cls, detector: BaseIssueDetector) -> None:
        """
        Register an issue detector.
        
        Args:
            detector: The detector instance to register
        """
        # Avoid duplicate registration
        detector_name = detector.get_name()
        if any(d.get_name() == detector_name for d in cls._detectors):
            logger.debug(f"Detector '{detector_name}' already registered, skipping")
            return
        
        cls._detectors.append(detector)
        # Get supported languages for logging
        languages = [lang for lang in ['python', 'csharp', 'java', 'javascript', 'typescript'] 
                    if detector.is_language_supported(lang)]
        logger.info(f"Registered detector: {detector_name} (supports: {', '.join(languages)})")

    @classmethod
    def get_detectors_for_language(cls, language: str) -> List[BaseIssueDetector]:
        """
        Get all detectors that support a language.
        
        Args:
            language: Language name
        
        Returns:
            List of compatible detectors
        """
        return [
            d for d in cls._detectors
            if d.is_language_supported(language)
        ]

    @classmethod
    def get_all_detectors(cls) -> List[BaseIssueDetector]:
        """Get all registered detectors."""
        return cls._detectors.copy()

    @classmethod
    def clear(cls) -> None:
        """Clear all registered detectors. Useful for testing."""
        cls._detectors.clear()
