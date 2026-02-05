"""
Canonical set of java.lang types that are always implicitly imported.

This is the single source of truth used by both the import resolver
and the node builder to avoid inconsistencies.
"""

# Types that live in java.lang and are auto-imported by the Java compiler (JLS 7.5.5).
# This list covers the most commonly referenced types; it is not exhaustive.
JAVA_LANG_TYPES = frozenset({
    # Core classes
    'Object', 'Class', 'String', 'StringBuilder', 'StringBuffer',

    # Primitive wrappers
    'Integer', 'Long', 'Double', 'Float', 'Boolean', 'Byte',
    'Short', 'Character', 'Void', 'Number',

    # Common interfaces in java.lang
    'Comparable', 'Cloneable', 'Iterable', 'AutoCloseable',
    'Runnable', 'CharSequence', 'Appendable', 'Readable',

    # Throwable hierarchy (java.lang only)
    'Throwable', 'Exception', 'RuntimeException', 'Error',
    'NullPointerException', 'IllegalArgumentException',
    'IllegalStateException', 'UnsupportedOperationException',
    'IndexOutOfBoundsException', 'ClassCastException',
    'ArithmeticException', 'ClassNotFoundException',
    'InterruptedException', 'StackOverflowError',
    'OutOfMemoryError', 'AssertionError',
    'StackTraceElement',

    # System & concurrency
    'System', 'Math', 'Thread', 'Runtime',
    'Process', 'ProcessBuilder', 'ClassLoader',
    'ThreadLocal', 'InheritableThreadLocal',

    # Annotations
    'Override', 'Deprecated', 'SuppressWarnings',
    'FunctionalInterface', 'SafeVarargs',

    # Enum & Record base
    'Enum', 'Record',
})

# Primitive types (not classes, no java.lang prefix needed)
JAVA_PRIMITIVES = frozenset({
    'int', 'long', 'double', 'float', 'boolean', 'byte',
    'short', 'char', 'void',
})
