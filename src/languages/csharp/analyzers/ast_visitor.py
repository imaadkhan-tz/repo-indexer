"""
AST visitor implementation for C# analyzer.

Handles traversal and processing of C# AST nodes using Tree-sitter.
"""

import logging
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

from ....core.models import NodeInfo, NodeKind, EdgeType, Issue, Edge
from ..builders import NodeBuilder, EdgeBuilder
from .import_resolver import CsharpImportResolver
from ...base import BaseASTVisitor

logger = logging.getLogger(__name__)


class CsharpASTVisitor(BaseASTVisitor):
    """
    AST visitor for C# code analysis.
    
    This class walks the C# syntax tree using Tree-sitter and extracts:
    - Namespace, class, method, and variable definitions
    - Using statements and dependencies
    - Method calls and instantiations
    - Type annotations
    - Documentation comments
    """
    
    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        source: str,
        node_builder: NodeBuilder,
        edge_builder: EdgeBuilder,
        imports: CsharpImportResolver,
        module_node: NodeInfo,
        issue_detectors: Optional[List] = None,
        detect_issues: bool = False,
    ):
        """
        Initialize the Tree-sitter visitor.
        
        Args:
            repo_root: Repository root directory
            file_path: Path to the file being analyzed
            source: Source code content
            node_builder: Node builder instance
            edge_builder: Edge builder instance
            imports: Import resolver
            module_node: The module node info
            issue_detectors: Optional list of issue detector instances
            detect_issues: Whether to run issue detection
        """
        # Initialize BaseASTVisitor with repo_root for relative path computation
        BaseASTVisitor.__init__(self, file_path, source, repo_root=repo_root)

        self.repo_root = repo_root
        self.node_builder = node_builder
        self.edge_builder = edge_builder
        self.imports = imports
        self.module_node = module_node
        self.detectors = issue_detectors or []
        self.detect_issues = detect_issues
        self.issues: List[Issue] = []
        
        # Stack to track current scope (namespace, class, method)
        self.scope_stack: List[str] = []
    
    # Helper methods
    def visit(self, node: Any) -> None:
        """
        Visit the AST tree and extract information.
        
        This implements the abstract method from BaseASTVisitor.
        For Tree-sitter, we recursively visit nodes.
        
        Args:
            node: The root node of the Tree-sitter AST
        """
        self._visit_node(node)
    
    def _visit_node(self, node: Any):
        """Internal method to visit a node and its children."""
        method_name = f"visit_{node.type}"
        if hasattr(self, method_name):
            getattr(self, method_name)(node)
        else:
            self.visit_children(node)
            
    def visit_children(self, node: Any):
        """Visit all children of a node."""
        for child in node.children:
            self._visit_node(child)
            
    def _get_text(self, node: Any) -> str:
        """Get text content of a node."""
        if not node:
            return ""
        return node.text.decode('utf-8') if isinstance(node.text, bytes) else node.text

    def _get_identifier(self, node: Any) -> str:
        """Extract identifier from a declaration node."""
        # Usually the identifier is a child node of type 'identifier'
        for child in node.children:
            if child.type == 'identifier':
                return self._get_text(child)
        return ""
    
    def _resolve_type_with_global_context(self, type_name: str) -> str:
        """
        Resolve a type name to its fully qualified name using global symbol table.
        
        This enhances type resolution by checking the global symbol table first,
        then falling back to import resolver's potential qnames.
        
        Args:
            type_name: The type name to resolve
            
        Returns:
            Fully qualified type name
        """
        # Use import resolver's enhanced resolution if available
        if hasattr(self.imports, 'resolve_with_global_context'):
            resolved = self.imports.resolve_with_global_context(type_name)
            if resolved:
                return resolved
        
        # Fallback to potential qnames
        potential_qnames = self.imports.get_potential_qnames(type_name)
        return potential_qnames[0] if potential_qnames else type_name

    def _detect_issues(self, tree_sitter_node: Any, entity: NodeInfo):
        """Run issue detectors on node."""
        if not self.detect_issues:
            return

        context = {
            "file": str(self.relative_file_path),
            "span": entity.span,
            "entity_id": entity.id,
            "qname": entity.qname,
            "language": "csharp",
        }

        for detector in self.detectors:
            # Check if detector supports this language
            supported = detector.get_supported_languages()
            if supported and "csharp" not in supported:
                continue

            # Pass the NodeInfo (entity) to the detector
            detected_issues = detector.detect(entity, context)
            self.issues.extend(detected_issues)

    def visit_compilation_unit(self, node: Any):
        """Root node."""
        self.visit_children(node)

    def visit_using_directive(self, node: Any):
        """Handle using statements."""
        # Format: using System; or using Alias = System;
        
        # Check if this is an alias directive (has '=' token)
        has_equals = False
        alias = None
        target_name = None
        
        # Parse children to detect alias pattern: using Alias = Namespace;
        for i, child in enumerate(node.children):
            # Check for '=' token (could be type '=' or just text content)
            if child.type == '=' or self._get_text(child) == '=':
                has_equals = True
                # Alias is the identifier before '='
                if i > 0:
                    for j in range(i - 1, -1, -1):
                        if node.children[j].type == 'identifier':
                            alias = self._get_text(node.children[j])
                            break
                # Target namespace is after '='
                if i < len(node.children) - 1:
                    for j in range(i + 1, len(node.children)):
                        if node.children[j].type in ('qualified_name', 'identifier'):
                            target_name = self._get_text(node.children[j])
                            break
                break
        
        # If no alias pattern, use standard approach
        if not has_equals:
            name_node = node.child_by_field_name('name')
            if not name_node:
                # Try finding qualified_name or identifier children
                for child in node.children:
                    if child.type in ('qualified_name', 'identifier'):
                        name_node = child
                        break
            
            if name_node:
                target_name = self._get_text(name_node)
        
        if target_name:
            self.imports.add_using(target_name, alias)
            
            # Create edge with alias metadata if present
            target_node = self.node_builder.external_node(target_name)
            edge_kwargs = {}
            if alias:
                edge_kwargs['alias'] = alias
                
            self.edge_builder.add_edge(
                self.module_node.id,
                target_node.id,
                EdgeType.IMPORTS,
                **edge_kwargs
            )

    def visit_namespace_declaration(self, node: Any):
        """Handle namespace declarations."""
        name_node = node.child_by_field_name('name')
        if name_node:
            namespace = self._get_text(name_node)
            
            # Create namespace node (MODULE kind for consistency with Python)
            namespace_qname = namespace
            namespace_node = self.node_builder.ensure_node(
                self.node_builder.mk_node(NodeKind.MODULE, namespace_qname, namespace, node)
            )
            
            # Link namespace to module/file
            self.edge_builder.add_edge(self.module_node.id, namespace_node.id, EdgeType.DECLARES)
            self.edge_builder.add_edge(namespace_node.id, self.module_node.id, EdgeType.DEFINES)
            
            # Add content for namespace
            self.edge_builder.add_content(
                namespace_node.id,
                namespace_node.kind,
                namespace_node.qname,
                namespace_node.file,
                code=self.node_builder.slice_text(node)
            )
            
            self.scope_stack.append(namespace)
            previous_namespace = self.imports.current_namespace
            self.imports.current_namespace = namespace

        body = node.child_by_field_name('body')
        if body:
            self.visit_children(body)

        if name_node:
            self.scope_stack.pop()
            self.imports.current_namespace = previous_namespace

    def visit_class_declaration(self, node: Any):
        """Handle class declarations."""
        name = self._get_identifier(node)
        if not name:
            return

        # Construct qualified name
        qname = ".".join(self.scope_stack + [name])
        
        class_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(NodeKind.CLASS, qname, name, node)
        )
        
        # Run issue detectors on class
        self._detect_issues(node, class_node)
        
        # Add edges
        self.edge_builder.add_edge(self.module_node.id, class_node.id, EdgeType.DECLARES)
        self.edge_builder.add_edge(class_node.id, self.module_node.id, EdgeType.DEFINES)
        
        # Add content
        self.edge_builder.add_content(
            class_node.id,
            class_node.kind,
            class_node.qname,
            class_node.file,
            code=self.node_builder.slice_text(node)
        )
        
        # Handle base list (inheritance and interfaces)
        base_list = node.child_by_field_name('base_list')
        if base_list:
            for child in base_list.children:
                if child.type in ('identifier', 'qualified_name', 'generic_name'):
                    base_name = self._get_text(child)
                    # Use enhanced type resolution with global context
                    target_qname = self._resolve_type_with_global_context(base_name)
                    
                    base_node = self.node_builder.external_node(target_qname)
                    
                    # Distinguish interfaces from base classes
                    # Convention: interfaces start with 'I' followed by uppercase letter
                    simple_name = base_name.split('.')[-1]
                    is_interface = (len(simple_name) > 1 and 
                                   simple_name.startswith('I') and 
                                   simple_name[1].isupper())
                    
                    if is_interface:
                        self.edge_builder.add_edge(class_node.id, base_node.id, EdgeType.IMPLEMENTS)
                        logger.debug(f"Class '{name}' implements interface '{base_name}'")
                    else:
                        self.edge_builder.add_edge(class_node.id, base_node.id, EdgeType.INHERITS)
                        logger.debug(f"Class '{name}' inherits from '{base_name}'")

        # Visit body
        self.scope_stack.append(name)
        body = node.child_by_field_name('body')
        if body:
            self.visit_children(body)
        self.scope_stack.pop()

    def visit_method_declaration(self, node: Any):
        """Handle method declarations."""
        name = self._get_identifier(node)
        if not name:
            return

        qname = ".".join(self.scope_stack + [name])
        
        # Check if inside class
        in_class = len(self.scope_stack) > 0 # Simplified check
        kind = NodeKind.METHOD if in_class else NodeKind.FUNCTION
        
        method_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(kind, qname, name, node)
        )
        
        # Run issue detectors on method
        self._detect_issues(node, method_node)
        
        if in_class:
            class_qname = ".".join(self.scope_stack)
            # Find class node (should exist in symbol table or nodes)
            # For now, assume it's the last visited class
            # In a robust impl, we'd look it up
            class_node = self.node_builder.symbol_table.get(class_qname)
            if class_node:
                self.edge_builder.add_edge(method_node.id, class_node.id, EdgeType.MEMBER_OF)
        
        # Add content
        self.edge_builder.add_content(
            method_node.id,
            method_node.kind,
            method_node.qname,
            method_node.file,
            code=self.node_builder.slice_text(node)
        )
        
        # Return type
        return_type = node.child_by_field_name('type')
        if return_type:
            return_type_name = self._get_text(return_type)
            # Use enhanced type resolution
            target_qname = self._resolve_type_with_global_context(return_type_name)
            
            return_node = self.node_builder.external_node(target_qname)
            self.edge_builder.add_edge(
                method_node.id,
                return_node.id,
                EdgeType.RETURNS,
                annotation_type='return'
            )

        # Parameters
        parameter_list = node.child_by_field_name('parameters')
        if parameter_list:
            for child in parameter_list.children:
                if child.type == 'parameter':
                    param_name = self._get_text(child.child_by_field_name('name'))
                    param_type = self._get_text(child.child_by_field_name('type'))
                    
                    param_qname = f"{qname}.{param_name}"
                    param_node = self.node_builder.ensure_node(
                        self.node_builder.mk_node(NodeKind.VARIABLE, param_qname, param_name, child)
                    )
                    
                    self.edge_builder.add_edge(
                        method_node.id,
                        param_node.id,
                        EdgeType.PARAMETER,
                        parameter=param_name
                    )
                    
                    if param_type:
                        # Use enhanced type resolution
                        type_qname = self._resolve_type_with_global_context(param_type)
                        type_node = self.node_builder.external_node(type_qname)
                        self.edge_builder.add_edge(
                            param_node.id,
                            type_node.id,
                            EdgeType.ANNOTATED_WITH,
                            annotation_type='parameter_type'
                        )

        # Visit body
        self.scope_stack.append(name)
        body = node.child_by_field_name('body')
        if body:
            self.visit_children(body)
        self.scope_stack.pop()

    def visit_property_declaration(self, node: Any):
        """Handle property declarations."""
        name = self._get_identifier(node)
        if not name:
            return
            
        qname = ".".join(self.scope_stack + [name])
        
        # Properties are like methods/fields mixed. We'll treat them as variables/fields for now
        # or maybe methods if they have logic. Let's use VARIABLE for simplicity but maybe add a property tag
        prop_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(NodeKind.VARIABLE, qname, name, node, is_property=True)
        )
        
        class_qname = ".".join(self.scope_stack)
        class_node = self.node_builder.symbol_table.get(class_qname)
        if class_node:
            self.edge_builder.add_edge(prop_node.id, class_node.id, EdgeType.MEMBER_OF)
            
        # Type
        type_node = node.child_by_field_name('type')
        if type_node:
            type_name = self._get_text(type_node)
            # Use enhanced type resolution
            type_qname = self._resolve_type_with_global_context(type_name)
            target_node = self.node_builder.external_node(type_qname)
            self.edge_builder.add_edge(prop_node.id, target_node.id, EdgeType.ANNOTATED_WITH)

        self.edge_builder.add_content(
            prop_node.id,
            prop_node.kind,
            prop_node.qname,
            prop_node.file,
            code=self.node_builder.slice_text(node)
        )

    def visit_field_declaration(self, node: Any):
        """Handle field declarations."""
        # Field declaration can have multiple declarators: int x, y;
        # Structure: field_declaration -> variable_declaration -> variable_declarator
        
        # Actually tree-sitter-c-sharp structure:
        # field_declaration
        #   type
        #   variable_declaration
        #     variable_declarator
        #       name
        #       initializer (optional)
        
        type_node = node.child_by_field_name('type')
        type_name = self._get_text(type_node) if type_node else "var"
        
        variable_declaration = node.child_by_field_name('declaration') # In some versions
        # Or children loop
        
        for child in node.children:
            if child.type == 'variable_declarator':
                name = self._get_text(child.child_by_field_name('name'))
                qname = ".".join(self.scope_stack + [name])
                
                field_node = self.node_builder.ensure_node(
                    self.node_builder.mk_node(NodeKind.VARIABLE, qname, name, child)
                )
                
                class_qname = ".".join(self.scope_stack)
                class_node = self.node_builder.symbol_table.get(class_qname)
                if class_node:
                    self.edge_builder.add_edge(field_node.id, class_node.id, EdgeType.MEMBER_OF)
                
                # Type edge
                type_qname = self._resolve_type_with_global_context(type_name)
                target_node = self.node_builder.external_node(type_qname)
                self.edge_builder.add_edge(field_node.id, target_node.id, EdgeType.ANNOTATED_WITH)
                
                # Check for field initialization (e.g., private MyClass _service = new MyClass();)
                initializer = child.child_by_field_name('value')
                if initializer:
                    # Check if initializer is an object_creation_expression
                    for init_child in initializer.children:
                        if init_child.type == 'object_creation_expression':
                            # Extract the type being instantiated
                            init_type_node = init_child.child_by_field_name('type')
                            if init_type_node:
                                init_type_name = self._get_text(init_type_node)
                                # Use enhanced type resolution
                                init_type_qname = self._resolve_type_with_global_context(init_type_name)
                                
                                init_class_node = self.node_builder.external_node(init_type_qname)
                                self.edge_builder.add_edge(
                                    field_node.id,
                                    init_class_node.id,
                                    EdgeType.INSTANCE_OF,
                                    initialized_at='field_declaration'
                                )
                                logger.debug(f"Field '{name}' instantiates '{init_type_name}'")
                
                self.edge_builder.add_content(
                    field_node.id,
                    field_node.kind,
                    field_node.qname,
                    field_node.file,
                    code=self.node_builder.slice_text(node)
                )
        
    def visit_local_declaration_statement(self, node: Any):
        """Handle local variable declarations."""
        # Structure: local_declaration_statement -> variable_declaration -> variable_declarator
        variable_declaration = node.child_by_field_name('declaration')
        if not variable_declaration:
            return
            
        type_node = variable_declaration.child_by_field_name('type')
        type_name = self._get_text(type_node) if type_node else "var"
        
        for child in variable_declaration.children:
            if child.type == 'variable_declarator':
                name = self._get_text(child.child_by_field_name('name'))
                # Local variable qname: method_qname.var_name
                # We need current method scope
                if not self.scope_stack:
                    continue
                    
                qname = f"{'.'.join(self.scope_stack)}.{name}"
                
                var_node = self.node_builder.ensure_node(
                    self.node_builder.mk_node(NodeKind.VARIABLE, qname, name, child)
                )
                
                # Edge from method to variable (DECLARES)
                # Find the method/function in scope stack (last element should be method)
                method_qname = '.'.join(self.scope_stack)
                method_node = self.node_builder.symbol_table.get(method_qname)
                if method_node:
                    self.edge_builder.add_edge(
                        method_node.id, 
                        var_node.id, 
                        EdgeType.DECLARES,
                        context='local_variable'
                    )
                    logger.debug(f"Linked local variable '{name}' to method '{method_qname}'")
                
                # Check for initialization with object_creation_expression
                initializer = child.child_by_field_name('value')
                if initializer:
                    for init_child in initializer.children:
                        if init_child.type == 'object_creation_expression':
                            init_type_node = init_child.child_by_field_name('type')
                            if init_type_node:
                                init_type_name = self._get_text(init_type_node)
                                # Use enhanced type resolution
                                init_type_qname = self._resolve_type_with_global_context(init_type_name)
                                
                                init_class_node = self.node_builder.external_node(init_type_qname)
                                self.edge_builder.add_edge(
                                    var_node.id,
                                    init_class_node.id,
                                    EdgeType.INSTANCE_OF,
                                    initialized_at='local_declaration'
                                )
                                logger.debug(f"Local variable '{name}' instantiates '{init_type_name}'")

    def visit_invocation_expression(self, node: Any):
        """Handle function calls."""
        expression = node.child_by_field_name('function')
        if not expression:
            expression = node.children[0]
            
        target_name = self._get_text(expression)
        
        # Identify caller (current method)
        if not self.scope_stack:
            return
            
        caller_qname = '.'.join(self.scope_stack)
        caller_node = self.node_builder.symbol_table.get(caller_qname)
        
        if not caller_node:
            return

        # Resolve target
        # This is hard without full symbol table. We try best guess.
        # If target_name is simple "Method", it might be "CurrentClass.Method" or "this.Method"
        # If "obj.Method", we need type of obj.
        
        # Simplified: just create external node or link if we know it
        # Check if it's a known symbol
        target_node = None
        
        # 1. Check local symbol table (e.g. method in same class)
        if "." not in target_name:
            # Try class.method
            if len(self.scope_stack) > 1:
                potential_qname = f"{'.'.join(self.scope_stack[:-1])}.{target_name}"
                target_node = self.node_builder.symbol_table.get(potential_qname)
            
        if not target_node:
            # Create external node
            target_node = self.node_builder.external_node(target_name)
            
        self.edge_builder.add_edge(
            caller_node.id,
            target_node.id,
            EdgeType.CALLS,
            line=node.start_point[0] + 1
        )
    
    def visit_object_creation_expression(self, node: Any):
        """Handle object instantiation (new Type())."""
        type_node = node.child_by_field_name('type')
        if not type_node:
            self.visit_children(node)
            return
            
        type_name = self._get_text(type_node)
        
        # Identify caller (current method)
        if not self.scope_stack:
            self.visit_children(node)
            return
            
        caller_qname = '.'.join(self.scope_stack)
        caller_node = self.node_builder.symbol_table.get(caller_qname)
        
        if not caller_node:
            self.visit_children(node)
            return
        
        # Resolve type through imports with global context
        target_qname = self._resolve_type_with_global_context(type_name)
        
        # Create node for the class being instantiated
        target_node = self.node_builder.external_node(target_qname)
        
        # Create INSTANTIATES edge (constructor call)
        self.edge_builder.add_edge(
            caller_node.id,
            target_node.id,
            EdgeType.INSTANTIATES,
            line=node.start_point[0] + 1,
            context='constructor'
        )
        
        logger.debug(f"Method '{caller_qname}' instantiates '{type_name}'")
        
        self.visit_children(node)

    def visit_member_access_expression(self, node: Any):
        """Handle member access (obj.Prop)."""
        # Structure: expression . name
        expression = node.child_by_field_name('expression')
        name_node = node.child_by_field_name('name')
        
        if not name_node:
            self.visit_children(node)
            return
            
        member_name = self._get_text(name_node)
        
        # Identify caller
        if not self.scope_stack:
            self.visit_children(node)
            return
            
        caller_qname = self.scope_stack[-1]
        caller_node = self.node_builder.symbol_table.get(caller_qname)
        
        if caller_node:
            # We don't know the type of expression easily, so we create an external node for the member
            # Or if expression is 'this', we look up in current class
            
            target_node = self.node_builder.external_node(member_name) # Simplified
            
            self.edge_builder.add_edge(
                caller_node.id,
                target_node.id,
                EdgeType.USES,
                attribute=member_name,
                line=node.start_point[0] + 1
            )
            
        self.visit_children(node)

    def visit_identifier(self, node: Any):
        """Handle identifier references."""
        # Filter out declarations by checking parent type
        parent = node.parent
        if not parent:
            return
            
        declaration_types = {
            'class_declaration', 'method_declaration', 'variable_declarator',
            'parameter', 'property_declaration', 'namespace_declaration',
            'using_directive', 'field_declaration', 'enum_declaration',
            'interface_declaration', 'struct_declaration', 'record_declaration'
        }
        
        if parent.type in declaration_types:
            return
            
        # Also skip if it's the name part of a member access (handled in visit_member_access_expression)
        if parent.type == 'member_access_expression' and parent.child_by_field_name('name') == node:
            return
            
        # Skip if it's the function part of invocation (handled in visit_invocation_expression)
        if parent.type == 'invocation_expression' and parent.child_by_field_name('function') == node:
            return

        name = self._get_text(node)
        
        # Identify caller
        if not self.scope_stack:
            return
            
        caller_qname = self.scope_stack[-1]
        caller_node = self.node_builder.symbol_table.get(caller_qname)
        
        if not caller_node:
            return
            
        # Resolve or create external
        target_node = None
        
        # Check local symbol table
        # Try to resolve as local variable or class member
        # Simplified resolution
        potential_qname = f"{'.'.join(self.scope_stack[:-1])}.{name}"
        target_node = self.node_builder.symbol_table.get(potential_qname)
        
        if not target_node:
            target_node = self.node_builder.external_node(name)
            
        self.edge_builder.add_edge(
            caller_node.id,
            target_node.id,
            EdgeType.REFERENCES,
            name=name,
            line=node.start_point[0] + 1
        )
    
    def get_results(self) -> Tuple[Dict[str, NodeInfo], List[Edge], List[Issue]]:
        """
        Get the results of the AST traversal.
        
        This method implements the abstract method from BaseASTVisitor.
        
        Returns:
            Tuple of (nodes, edges, issues)
        """
        return (
            self.node_builder.nodes,
            self.edge_builder.edges,
            self.issues
        )
