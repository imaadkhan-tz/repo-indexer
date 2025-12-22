"""
Python import resolution.

Tracks imports and aliases for Python modules to resolve identifiers
to their fully qualified names.
"""

from typing import Dict, List, Optional, Set, Tuple, Any

from ...base import BaseImportResolver


class PythonImportResolver(BaseImportResolver):
    """
    Tracks imports and aliases for a Python module.
    
    This class maintains mappings between local names (aliases) and their
    fully qualified names to enable accurate dependency tracking and
    call graph construction.
    
    Attributes:
        module_name: The name of the current module
        alias_to_target: Mapping from local names to fully qualified names
        imported_modules: Set of all imported module names
    """

    def __init__(self, module_name: str):
        """
        Initialize the import resolver.
        
        Args:
            module_name: Fully qualified name of the current module
        """
        super().__init__(module_name)
        self.alias_to_target: Dict[str, str] = {}
        self.imported_modules: Set[str] = set()
        self.global_symbol_table: Optional[Dict[str, Any]] = None

    def add_import(self, name: str, alias: Optional[str] = None, **kwargs):
        """
        Add an import statement (e.g., import foo as bar).
        
        Args:
            name: The module name being imported
            alias: Optional alias for the imported module
            **kwargs: Additional arguments (ignored for Python)
            
        Example:
            >>> resolver = PythonImportResolver("mymodule")
            >>> resolver.add_import("numpy", "np")
            >>> resolver.resolve("np")
            'numpy'
        """
        self.imported_modules.add(name)
        if alias:
            self.alias_to_target[alias] = name
        else:
            head = name.split(".")[0]
            self.alias_to_target[head] = head

    def add_from_import(
        self,
        module: Optional[str],
        names: List[Tuple[str, Optional[str]]],
        level: int
    ):
        """
        Add a from...import statement.
        
        Handles both absolute and relative imports with proper resolution
        of dotted names and aliases. Converts relative imports to absolute
        paths based on the current module's location.
        
        Args:
            module: The module being imported from (None for relative imports)
            names: List of (name, alias) tuples for imported items
            level: Number of dots in relative import (0 for absolute)
            
        Examples:
            >>> resolver = PythonImportResolver("mymodule")
            >>> # from os.path import join as path_join
            >>> resolver.add_from_import("os.path", [("join", "path_join")], 0)
            >>> resolver.resolve("path_join")
            'os.path.join'
            
            >>> # from . import utils (relative import)
            >>> resolver = PythonImportResolver("mypackage.submodule")
            >>> resolver.add_from_import(None, [("utils", None)], 1)
            >>> resolver.resolve("utils")
            'mypackage.utils'
        """
        # Convert relative imports to absolute paths
        if level > 0:
            # Relative import - resolve based on current module location
            # e.g., if current module is "src.agent.configure_agent"
            # and import is "from .mpulse_agent import MpulseAgent" (level=1)
            # then base should be "src.agent" (parent package)
            
            current_parts = self.module_name.split('.')
            # level=1 means current package, level=2 means parent package, etc.
            parent_depth = level - 1
            
            if parent_depth >= len(current_parts):
                # Relative import goes beyond package root - keep as-is with dots
                base = ("." * level + (module or "")).rstrip(".")
            else:
                # Calculate absolute package path
                if parent_depth > 0:
                    parent_package = '.'.join(current_parts[:-parent_depth])
                else:
                    parent_package = '.'.join(current_parts[:-1])  # Current package
                
                if module:
                    base = f"{parent_package}.{module}" if parent_package else module
                else:
                    base = parent_package
        else:
            # Absolute import
            base = module or ""
        
        base = base.rstrip(".")
        
        for name, asname in names:
            key = asname or name
            target = f"{base}.{name}" if base else name
            self.alias_to_target[key] = target
        
        if base:
            self.imported_modules.add(base)

    def resolve(self, identifier: str) -> Optional[str]:
        """
        Resolve an identifier to its full qualified name.
        
        Args:
            identifier: The local name to resolve
            
        Returns:
            Fully qualified name if found, None otherwise
            
        Example:
            >>> resolver = PythonImportResolver("mymodule")
            >>> resolver.add_import("pandas", "pd")
            >>> resolver.resolve("pd")
            'pandas'
            >>> resolver.resolve("unknown")
            None
        """
        return self.alias_to_target.get(identifier)

    def get_all_imports(self) -> List[str]:
        """
        Get all imported modules/packages.
        
        Returns:
            List of imported module names
        """
        return list(self.imported_modules)
    
    def set_global_symbol_table(self, symbol_table: Dict[str, Any]):
        """
        Set the global symbol table for cross-file entity resolution.
        
        Args:
            symbol_table: Global symbol table from GraphBuilder
        """
        self.global_symbol_table = symbol_table
    
    def resolve_with_global_context(self, identifier: str) -> Optional[Tuple[str, Any]]:
        """
        Resolve an identifier using both local imports and global symbol table.
        
        This method enhances resolution by checking the global symbol table
        for entities defined in other files.
        
        Args:
            identifier: The identifier to resolve
            
        Returns:
            Tuple of (qualified_name, node_info) if found, None otherwise
        """
        # First try local resolution
        local_qname = self.resolve(identifier)
        
        # Check global symbol table
        if self.global_symbol_table:
            if local_qname and local_qname in self.global_symbol_table:
                return (local_qname, self.global_symbol_table[local_qname])
            
            # Try searching by simple name
            for qname, node_info in self.global_symbol_table.items():
                if qname.endswith(f'.{identifier}') or qname == identifier:
                    return (qname, node_info)
        
        # Return local resolution result without node info
        if local_qname:
            return (local_qname, None)
        
        return None
