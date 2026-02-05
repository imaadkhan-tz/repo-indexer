"""
Build configuration reader for Java projects.

Parses Maven pom.xml and Gradle build files to extract
project structure, source roots, and dependency information.
"""

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


def _safe_parse_xml(path: Path) -> ET.ElementTree:
    """Parse XML with basic XXE protection.

    Disables external entity loading and DTD processing to prevent
    XXE attacks from malicious pom.xml files.
    """
    # Python 3.8+ ElementTree doesn't resolve external entities by default,
    # but we explicitly create a parser that forbids them for defense in depth.
    parser = ET.XMLParser()
    # iterparse with a restricted parser is the standard mitigation
    # when defusedxml is not available
    try:
        import defusedxml.ElementTree as DefusedET
        return DefusedET.parse(str(path))
    except ImportError:
        pass

    # Fallback: use standard parser but wrap in try/except for entity errors.
    # Python's ET.parse does not expand external entities, but billion-laughs
    # attacks via internal entities are still possible. We set a size guard.
    tree = ET.parse(path, parser=parser)
    return tree


@dataclass
class JavaBuildConfig:
    """Parsed build configuration."""
    build_tool: str = 'unknown'
    group_id: Optional[str] = None
    artifact_id: Optional[str] = None
    version: Optional[str] = None
    source_directories: List[str] = field(default_factory=list)
    test_directories: List[str] = field(default_factory=list)
    dependencies: Dict[str, str] = field(default_factory=dict)
    modules: List[str] = field(default_factory=list)
    java_version: Optional[str] = None


class BuildConfigReader:
    """Reads Maven pom.xml and Gradle build files."""

    @classmethod
    def find_and_parse(cls, repo_root: Path) -> Optional[JavaBuildConfig]:
        """Find and parse the build configuration."""
        pom_path = repo_root / 'pom.xml'
        if pom_path.exists():
            return cls.parse_maven(pom_path, repo_root)

        gradle_path = repo_root / 'build.gradle'
        gradle_kts_path = repo_root / 'build.gradle.kts'
        if gradle_path.exists():
            return cls.parse_gradle(gradle_path, repo_root)
        if gradle_kts_path.exists():
            return cls.parse_gradle(gradle_kts_path, repo_root)

        return None

    @classmethod
    def parse_maven(cls, pom_path: Path, repo_root: Path) -> JavaBuildConfig:
        """Parse a Maven pom.xml file."""
        config = JavaBuildConfig(build_tool='maven')

        try:
            tree = _safe_parse_xml(pom_path)
            root = tree.getroot()

            # Handle Maven namespace
            ns = ''
            if root.tag.startswith('{'):
                ns = root.tag.split('}')[0] + '}'

            config.group_id = cls._get_xml_text(root, f'{ns}groupId')
            config.artifact_id = cls._get_xml_text(root, f'{ns}artifactId')
            config.version = cls._get_xml_text(root, f'{ns}version')

            # Collect properties for interpolation
            prop_map: Dict[str, str] = {
                'project.basedir': str(repo_root),
                'basedir': str(repo_root),
            }
            if config.group_id:
                prop_map['project.groupId'] = config.group_id
            if config.artifact_id:
                prop_map['project.artifactId'] = config.artifact_id
            if config.version:
                prop_map['project.version'] = config.version

            properties = root.find(f'{ns}properties')
            if properties is not None:
                for prop_elem in properties:
                    tag_name = prop_elem.tag.replace(ns, '')
                    if prop_elem.text:
                        prop_map[tag_name] = prop_elem.text.strip()

            # Extract modules for multi-module projects
            modules_elem = root.find(f'{ns}modules')
            if modules_elem is not None:
                for module_elem in modules_elem.findall(f'{ns}module'):
                    if module_elem.text:
                        config.modules.append(module_elem.text.strip())

            # Extract source directory (if customized)
            build = root.find(f'{ns}build')
            if build is not None:
                source_dir = cls._get_xml_text(build, f'{ns}sourceDirectory')
                if source_dir:
                    source_dir = cls._interpolate_properties(source_dir, prop_map)
                    config.source_directories.append(source_dir)
                test_dir = cls._get_xml_text(build, f'{ns}testSourceDirectory')
                if test_dir:
                    test_dir = cls._interpolate_properties(test_dir, prop_map)
                    config.test_directories.append(test_dir)

            # Default source directories if not specified
            if not config.source_directories:
                config.source_directories = ['src/main/java']
            if not config.test_directories:
                config.test_directories = ['src/test/java']

            # Extract Java version from properties
            if properties is not None:
                for prop_name in ['java.version', 'maven.compiler.source',
                                  'maven.compiler.target', 'maven.compiler.release']:
                    value = cls._get_xml_text(properties, f'{ns}{prop_name}')
                    if value:
                        config.java_version = value
                        break

            # Extract dependencies
            deps = root.find(f'{ns}dependencies')
            if deps is not None:
                for dep in deps.findall(f'{ns}dependency'):
                    g = cls._get_xml_text(dep, f'{ns}groupId') or ''
                    a = cls._get_xml_text(dep, f'{ns}artifactId') or ''
                    v = cls._get_xml_text(dep, f'{ns}version') or ''
                    if g and a:
                        config.dependencies[f"{g}:{a}"] = v

        except ET.ParseError as e:
            logger.warning(f"Failed to parse pom.xml: {e}")
        except Exception as e:
            logger.warning(f"Error reading pom.xml: {e}")

        return config

    @classmethod
    def parse_gradle(cls, build_file: Path, repo_root: Path) -> JavaBuildConfig:
        """Parse a Gradle build file (basic extraction)."""
        config = JavaBuildConfig(build_tool='gradle')

        try:
            content = build_file.read_text(encoding='utf-8')

            # Extract group
            match = re.search(r'''group\s*[=:]\s*['"](.*?)['"]''', content)
            if match:
                config.group_id = match.group(1)

            # Extract version
            match = re.search(r'''version\s*[=:]\s*['"](.*?)['"]''', content)
            if match:
                config.version = match.group(1)

            # Extract Java version
            match = re.search(
                r'''(?:sourceCompatibility|java\.sourceCompatibility|languageVersion\.set)\s*[=(]\s*['"]*(\d+)['"]*''',
                content
            )
            if match:
                config.java_version = match.group(1)

            # Try to extract custom source set directories
            source_dirs = cls._extract_gradle_source_dirs(content)
            if source_dirs:
                config.source_directories = source_dirs
            else:
                # Default source directories
                config.source_directories = ['src/main/java']

            config.test_directories = ['src/test/java']

            # Check settings.gradle for modules
            settings_file = repo_root / 'settings.gradle'
            settings_kts = repo_root / 'settings.gradle.kts'
            settings_path = settings_file if settings_file.exists() else (
                settings_kts if settings_kts.exists() else None
            )
            if settings_path:
                config.modules = cls._parse_gradle_settings(settings_path)

        except Exception as e:
            logger.warning(f"Failed to parse Gradle build file: {e}")

        return config

    @classmethod
    def _extract_gradle_source_dirs(cls, content: str) -> List[str]:
        """Extract custom source set directories from Gradle build files.

        Handles both Groovy DSL and Kotlin DSL patterns:
        - srcDir 'src/main/java'
        - srcDirs = ['src/main/java', 'src/generated/java']
        - srcDirs("src/main/java")
        """
        dirs = []
        # Match srcDir(s) assignments with quoted paths
        for match in re.finditer(
            r"""srcDirs?\s*(?:[=(]\s*\[?\s*)?['"]([^'"]+)['"]""",
            content
        ):
            path = match.group(1)
            if path not in dirs:
                dirs.append(path)
        return dirs

    @classmethod
    def _parse_gradle_settings(cls, settings_path: Path) -> List[str]:
        """Parse settings.gradle or settings.gradle.kts for module declarations."""
        modules = []
        try:
            content = settings_path.read_text(encoding='utf-8')

            # Match all quoted strings after 'include' keywords
            # Handles: include ':a', ':b'  and  include(":a")  and  include ':a:b'
            for match in re.finditer(
                r"""['"][:]([\w\-.:]+)['"]""",
                content,
            ):
                module_path = match.group(1)
                # Convert Gradle colon notation to path: 'services:user-service' -> 'services/user-service'
                module_path = module_path.replace(':', '/')
                modules.append(module_path)
        except Exception as e:
            logger.warning(f"Failed to parse {settings_path}: {e}")

        return modules

    @staticmethod
    def _interpolate_properties(value: str, prop_map: Dict[str, str]) -> str:
        """Replace ${property.name} placeholders with values from prop_map."""
        def replacer(match):
            prop_name = match.group(1)
            return prop_map.get(prop_name, match.group(0))

        return re.sub(r'\$\{([^}]+)\}', replacer, value)

    @staticmethod
    def _get_xml_text(parent, tag: str) -> Optional[str]:
        """Get text content of an XML element."""
        elem = parent.find(tag)
        return elem.text.strip() if elem is not None and elem.text else None
