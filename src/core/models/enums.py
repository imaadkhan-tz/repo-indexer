"""
Enumerations used across the models package.
"""

from enum import Enum


class NodeKind(str, Enum):
    """Types of nodes in the code graph."""
    REPOSITORY = "REPOSITORY"
    FILE = "FILE"
    MODULE = "MODULE"
    CLASS = "CLASS"
    FUNCTION = "FUNCTION"
    METHOD = "METHOD"
    VARIABLE = "VARIABLE"
    EXTERNAL = "EXTERNAL"
    CONTENT = "CONTENT"
    VECTOR = "VECTOR"
    INTERFACE = "INTERFACE"
    ENUM = "ENUM"
    CONSTANT = "CONSTANT"
    NAMESPACE = "NAMESPACE"
    PROPERTY = "PROPERTY"
    DECORATOR = "DECORATOR"
    TYPE_ALIAS = "TYPE_ALIAS"


class EdgeType(str, Enum):
    """Types of edges (relationships) in the code graph."""
    CONTAINS = "CONTAINS"
    DECLARES = "DECLARES"
    DEFINES = "DEFINES"
    IMPORTS = "IMPORTS"
    INHERITS = "INHERITS"
    IMPLEMENTS = "IMPLEMENTS"
    MEMBER_OF = "MEMBER_OF"
    CALLS = "CALLS"
    INSTANTIATES = "INSTANTIATES"
    INSTANCE_OF = "INSTANCE_OF"
    REFERENCES = "REFERENCES"
    DECORATED_BY = "DECORATED_BY"
    HAS_CONTENT = "HAS_CONTENT"
    INDEXES = "INDEXES"
    USES = "USES"
    EXTENDS = "EXTENDS"
    ANNOTATED_WITH = "ANNOTATED_WITH"
    RETURNS = "RETURNS"
    RAISES = "RAISES"
    PARAMETER = "PARAMETER"
    TYPE_OF = "TYPE_OF"
    EXPORTS = "EXPORTS"


class IssueSeverity(str, Enum):
    """Severity levels for code issues."""
    CRITICAL = "CRITICAL"
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class IssueCategory(str, Enum):
    """Categories of code issues."""
    COMPLEXITY = "complexity"
    DOCUMENTATION = "documentation"
    CODE_SMELL = "code_smell"
    SECURITY = "security"
    PERFORMANCE = "performance"
    MAINTAINABILITY = "maintainability"
    BUG = "bug"
    STYLE = "style"
    DEPRECATED = "deprecated"
    SECRET_DETECTED = "secret_detected"
