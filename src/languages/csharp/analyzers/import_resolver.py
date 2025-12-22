"""
Import resolver for C# analyzer.

Handles resolution of using statements and namespaces.
"""

import logging
from typing import Dict, List, Optional, Set, Any

from ...base import BaseImportResolver

logger = logging.getLogger(__name__)


class CsharpImportResolver(BaseImportResolver):
    """
    Resolves C# using statements and namespaces.
    
    This class maintains mappings between local names (aliases) and their
    fully qualified names to enable accurate dependency tracking.
    
    Attributes:
        current_namespace: The namespace of the current file
        usings: Set of using statements (namespaces)
        aliases: Dictionary mapping aliases to fully qualified names
    """
    
    def __init__(self, namespace: str):
        """
        Initialize the import resolver.
        
        Args:
            namespace: The namespace of the current file
        """
        super().__init__(namespace)
        self.current_namespace = namespace
        self.usings: Set[str] = set()
        self.aliases: Dict[str, str] = {}
        self.global_symbol_table: Optional[Dict[str, any]] = None
        
        # Add default usings
        self.usings.add("System")
    
    def add_import(self, name: str, alias: Optional[str] = None, **kwargs):
        """
        Add a using statement.
        
        Args:
            name: The namespace being imported
            alias: Optional alias for the namespace
            **kwargs: Additional arguments (ignored for C#)
        """
        if alias:
            self.aliases[alias] = name
        else:
            self.usings.add(name)
    
    # For compatibility with C#-specific code
    def add_using(self, name: str, alias: Optional[str] = None):
        """Add a using statement (C#-specific alias for add_import)."""
        self.add_import(name, alias)
    
    def resolve(self, identifier: str) -> Optional[str]:
        """
        Resolve an identifier to its fully qualified name.
        
        This is a simplified resolution that checks:
        1. Aliases
        2. Current namespace
        3. Known usings (heuristic)
        
        Args:
            identifier: The identifier to resolve
        
        Returns:
            Fully qualified name if resolved, None otherwise
        """
        # Check aliases
        if identifier in self.aliases:
            return self.aliases[identifier]
        
        # If it's already qualified, return as is
        if "." in identifier:
            return identifier
            
        # We can't easily know which using contains the identifier without
        # a global index, so we return None to let the caller decide
        # or return a best guess if needed.
        
        # For now, we'll return None and let the visitor try to construct
        # potential qnames based on usings + identifier
        return None
    
    def get_all_imports(self) -> List[str]:
        """
        Get all imported namespaces.
        
        Returns:
            List of imported namespace names
        """
        return list(self.usings)
    
    def get_potential_qnames(self, identifier: str) -> List[str]:
        """
        Get list of potential fully qualified names for an identifier
        based on current namespace and usings.
        """
        candidates = []
        
        # 1. Current namespace
        if self.current_namespace:
            candidates.append(f"{self.current_namespace}.{identifier}")
        
        # 2. Usings
        for using in self.usings:
            candidates.append(f"{using}.{identifier}")
            
        # 3. Global (no namespace)
        candidates.append(identifier)
        
        return candidates
    
    def set_global_symbol_table(self, symbol_table: Dict[str, any]):
        """
        Set the global symbol table for cross-file entity resolution.
        
        Args:
            symbol_table: Global symbol table from GraphBuilder
        """
        self.global_symbol_table = symbol_table
        logger.debug(f"Global symbol table set with {len(symbol_table)} symbols")
    
    def resolve_with_global_context(self, identifier: str) -> Optional[str]:
        """
        Resolve an identifier using global symbol table.
        
        This method enhances resolution by checking the global symbol table
        to find the actual qualified name of types defined in other files.
        
        Args:
            identifier: The type name to resolve
            
        Returns:
            Fully qualified name if found in global symbol table, None otherwise
        """
        # Check aliases first
        if identifier in self.aliases:
            identifier = self.aliases[identifier]
        
        # If already qualified, check symbol table directly
        if "." in identifier:
            if self.global_symbol_table and identifier in self.global_symbol_table:
                return identifier
            return identifier  # Return as-is even if not found
        
        # Use global symbol table if available
        if self.global_symbol_table:
            # Try each potential qname
            candidates = self.get_potential_qnames(identifier)
            
            for candidate in candidates:
                if candidate in self.global_symbol_table:
                    logger.debug(f"Resolved '{identifier}' to '{candidate}' via global symbol table")
                    return candidate
            
            # Try simple name search
            for qname in self.global_symbol_table.keys():
                if qname.endswith(f".{identifier}"):
                    logger.debug(f"Resolved '{identifier}' to '{qname}' via name match")
                    return qname
        
        # Fallback to first candidate
        candidates = self.get_potential_qnames(identifier)
        return candidates[0] if candidates else identifier
