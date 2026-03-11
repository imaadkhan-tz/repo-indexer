"""
AST visitor for TypeScript/JavaScript using Tree-sitter.

This module implements the core AST traversal logic for extracting
code entities and relationships from TypeScript and JavaScript source files.
"""

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, TYPE_CHECKING

from ....core.models import NodeInfo, Edge, Issue, NodeKind, EdgeType
from ...base import BaseASTVisitor

if TYPE_CHECKING:
    from ..builders import NodeBuilder, EdgeBuilder
    from .import_resolver import TypeScriptImportResolver
    from .export_tracker import ExportTracker

logger = logging.getLogger(__name__)


class TypeScriptASTVisitor(BaseASTVisitor):
    """
    AST visitor for TypeScript/JavaScript using Tree-sitter.

    Traverses the Tree-sitter syntax tree and extracts:
    - Code entities (functions, classes, interfaces, etc.)
    - Relationships (calls, imports, inheritance, etc.)
    - Issues (complexity, documentation, etc.)
    """

    def __init__(
        self,
        file_path: Path,
        source: str,
        node_builder: 'NodeBuilder',
        edge_builder: 'EdgeBuilder',
        import_resolver: 'TypeScriptImportResolver',
        export_tracker: 'ExportTracker',
        module_path: str,
        detectors: List[Any] = None,
        repo_root: Optional[Path] = None,
    ):
        """
        Initialize the AST visitor.

        Args:
            file_path: Path to the file being analyzed
            source: Source code content
            node_builder: Builder for creating nodes
            edge_builder: Builder for creating edges
            import_resolver: Resolver for imports
            export_tracker: Tracker for exports
            module_path: Module path for qualified names
            detectors: List of issue detectors
            repo_root: Repository root for computing relative paths
        """
        super().__init__(file_path, source, repo_root=repo_root)
        self.source = source
        self.node_builder = node_builder
        self.edge_builder = edge_builder
        self.import_resolver = import_resolver
        self.export_tracker = export_tracker
        self.module_path = module_path
        self.detectors = detectors or []

        # Scope tracking for qualified names
        self.scope_stack: List[str] = []

        # Current context for edge building
        self._current_scope_id: Optional[str] = None
        self._current_class_id: Optional[str] = None
        self._current_function_id: Optional[str] = None

        # Track what's been exported (for inline export detection)
        self._exported_names: Set[str] = set()
        self._default_export_name: Optional[str] = None

        # Module node ID (for import/export edges)
        self._module_node_id: Optional[str] = None

        # Results
        self._issues: List[Issue] = []

    def visit(self, node: Any) -> None:
        """
        Visit the AST tree and extract information.

        Args:
            node: The root node of the AST
        """
        # Get module node ID from node_builder
        module_qname = self.module_path
        if module_qname in self.node_builder.symbol_table:
            self._module_node_id = self.node_builder.symbol_table[module_qname].id

        self._visit_node(node)

    def _visit_node(self, node: Any) -> None:
        """
        Recursively visit a node and its children.

        Args:
            node: Tree-sitter node to visit
        """
        if node is None:
            return

        # Dispatch to specific visitor method based on node type
        method_name = f"visit_{node.type}"
        if hasattr(self, method_name):
            getattr(self, method_name)(node)
        else:
            # Visit children by default
            self._visit_children(node)

    def _visit_children(self, node: Any) -> None:
        """
        Visit all children of a node.

        Args:
            node: Parent node
        """
        for child in node.children:
            self._visit_node(child)

    def get_results(self) -> Tuple[Dict[str, NodeInfo], List[Edge], List[Issue]]:
        """
        Get the results of the AST traversal.

        Returns:
            Tuple of (nodes, edges, issues)
        """
        return (
            self.node_builder.get_nodes(),
            self.edge_builder.get_edges(),
            self._issues,
        )

    # =========================================================================
    # Issue detection
    # =========================================================================

    def _detect_issues(self, ts_node: Any, entity: NodeInfo) -> None:
        """
        Run issue detectors on a code entity.

        Args:
            ts_node: Tree-sitter AST node (used for complexity calculation)
            entity: NodeInfo entity to check
        """
        if not self.detectors:
            return

        # Enrich metadata needed by detectors before running them
        self._enrich_detector_metadata(ts_node, entity)

        context = {
            "file": str(self.relative_file_path),
            "span": entity.span,
            "entity_id": entity.id,
            "qname": entity.qname,
            "language": entity.language,
        }

        for detector in self.detectors:
            supported = detector.get_supported_languages()
            if supported and entity.language not in supported:
                continue

            detected_issues = detector.detect(entity, context)
            self._issues.extend(detected_issues)

    def _enrich_detector_metadata(self, ts_node: Any, entity: NodeInfo) -> None:
        """
        Enrich a NodeInfo's metadata with fields needed by detectors.

        Computes and stores:
        - cyclomatic_complexity (for functions/methods)
        - parameter_count (for functions/methods)
        - lines_of_code (for functions/methods)
        - has_documentation (for all entities)
        - is_exported (for all entities)

        Args:
            ts_node: Tree-sitter AST node
            entity: NodeInfo to enrich
        """
        # Store docstring/documentation flag
        docstring = entity.metadata.get("docstring", "")
        if not docstring:
            doc = self._get_docstring(ts_node)
            if doc:
                entity.metadata["docstring"] = doc
                entity.metadata["has_documentation"] = True
            else:
                entity.metadata["has_documentation"] = False
        else:
            entity.metadata["has_documentation"] = bool(docstring.strip())

        # Store export status
        name = entity.name
        is_exported = (
            self._is_exported(ts_node)
            or name in self._exported_names
            or self._is_default_exported(ts_node)
            or name == self._default_export_name
        )
        entity.metadata["is_exported"] = is_exported

        # For functions and methods, compute additional metrics
        if entity.kind in (NodeKind.FUNCTION, NodeKind.METHOD):
            # Parameter count
            params = entity.metadata.get("parameters", [])
            entity.metadata["parameter_count"] = len(params)

            # Lines of code
            if entity.span:
                entity.metadata["lines_of_code"] = (
                    entity.span.end_line - entity.span.start_line + 1
                )

            # Cyclomatic complexity
            complexity = self._calculate_cyclomatic_complexity(ts_node)
            entity.metadata["cyclomatic_complexity"] = complexity

    def _calculate_cyclomatic_complexity(self, node: Any) -> int:
        """
        Calculate cyclomatic complexity for a function/method node.

        Complexity starts at 1 and increments for each:
        - if / else if
        - for / for...in / for...of
        - while / do...while
        - case clause (in switch)
        - catch clause
        - && (logical AND)
        - || (logical OR)
        - ?? (nullish coalescing)
        - ternary operator (? :)

        Args:
            node: Tree-sitter function/method node

        Returns:
            Cyclomatic complexity value
        """
        complexity = 1  # Base complexity

        # Node types that add to complexity
        branching_types = {
            'if_statement',
            'else_clause',       # else if counts, plain else does not add a path
            'for_statement',
            'for_in_statement',
            'while_statement',
            'do_statement',
            'switch_case',       # each case clause
            'catch_clause',
            'ternary_expression',
        }

        # Binary operators that add to complexity
        complexity_operators = {'&&', '||', '??'}

        def _walk(n: Any) -> int:
            count = 0

            if n.type in branching_types:
                # For else_clause, only count if it contains an if (else if)
                if n.type == 'else_clause':
                    has_if = any(c.type == 'if_statement' for c in n.children)
                    if not has_if:
                        # Plain 'else' doesn't add a new path, skip
                        pass
                    else:
                        # else if: the nested if_statement will be counted
                        pass
                else:
                    count += 1

            # Check for logical operators in binary expressions
            if n.type == 'binary_expression':
                operator_node = self._get_child_by_field(n, 'operator')
                if operator_node:
                    op_text = self._get_text(operator_node)
                    if op_text in complexity_operators:
                        count += 1
                else:
                    # Fallback: check text of children for operators
                    for child in n.children:
                        if child.type in ('&&', '||', '??'):
                            count += 1

            # Also check augmented_assignment and optional chaining
            if n.type == 'optional_chain_expression':
                pass  # Optional chaining doesn't add complexity

            for child in n.children:
                count += _walk(child)

            return count

        # Walk the function body (not the entire function node to avoid counting
        # the function declaration itself)
        body = self._get_child_by_field(node, 'body')
        if body:
            complexity += _walk(body)
        else:
            complexity += _walk(node)

        return complexity

    # =========================================================================
    # Helper methods
    # =========================================================================

    def _get_text(self, node: Any) -> str:
        """Get the text content of a node."""
        if node is None:
            return ""
        if hasattr(node, 'text') and node.text:
            return node.text.decode('utf-8')
        return ""

    def _get_child_by_field(self, node: Any, field_name: str) -> Optional[Any]:
        """Get a child node by its field name."""
        if node is None:
            return None
        return node.child_by_field_name(field_name)

    def _get_child_by_type(self, node: Any, type_name: str) -> Optional[Any]:
        """Get the first child with the given type."""
        if node is None:
            return None
        for child in node.children:
            if child.type == type_name:
                return child
        return None

    def _get_children_by_type(self, node: Any, type_name: str) -> List[Any]:
        """Get all children with the given type."""
        if node is None:
            return []
        return [child for child in node.children if child.type == type_name]

    def _has_child_type(self, node: Any, type_name: str) -> bool:
        """Check if node has a child of the given type."""
        return self._get_child_by_type(node, type_name) is not None

    def _get_identifier_name(self, node: Any) -> Optional[str]:
        """Get identifier name from node or its 'name' field."""
        if node is None:
            return None

        # Check for 'name' field first
        name_node = self._get_child_by_field(node, 'name')
        if name_node:
            return self._get_text(name_node)

        # Check for direct identifier child
        id_node = self._get_child_by_type(node, 'identifier')
        if id_node:
            return self._get_text(id_node)

        # If node itself is identifier
        if node.type == 'identifier':
            return self._get_text(node)

        return None

    def _build_qualified_name(self, name: str) -> str:
        """Build a fully qualified name using the current scope."""
        parts = [self.module_path] + self.scope_stack + [name]
        return ".".join(parts)

    def _is_exported(self, node: Any) -> bool:
        """Check if a declaration is exported (has export keyword as parent)."""
        parent = node.parent
        if parent and parent.type == 'export_statement':
            return True
        return False

    def _is_default_exported(self, node: Any) -> bool:
        """Check if a declaration is default exported."""
        parent = node.parent
        if parent and parent.type == 'export_statement':
            # Check for 'default' keyword
            for child in parent.children:
                if child.type == 'default':
                    return True
        return False

    def _get_string_value(self, node: Any) -> str:
        """Extract string value from a string node (removing quotes)."""
        text = self._get_text(node)
        if text.startswith(("'", '"', '`')):
            return text[1:-1]
        return text

    def _get_docstring(self, node: Any) -> Optional[str]:
        """Extract JSDoc comment preceding a node."""
        # Look for comment nodes before this node
        if node.prev_sibling and node.prev_sibling.type == 'comment':
            comment = self._get_text(node.prev_sibling)
            # Check if it's a JSDoc comment
            if comment.startswith('/**'):
                return comment
        return None

    def _current_scope_qname(self) -> str:
        """Get the qualified name of the current scope."""
        if self.scope_stack:
            return ".".join([self.module_path] + self.scope_stack)
        return self.module_path

    def _get_current_scope_node_id(self) -> str:
        """Get the node ID of the current scope (function, class, or module)."""
        if self._current_function_id:
            return self._current_function_id
        if self._current_class_id:
            return self._current_class_id
        if self._module_node_id:
            return self._module_node_id
        # Fallback to module path lookup
        if self.module_path in self.node_builder.symbol_table:
            return self.node_builder.symbol_table[self.module_path].id
        return ""

    # =========================================================================
    # Program (root) visitor
    # =========================================================================

    def visit_program(self, node: Any) -> None:
        """Visit program (root) node."""
        self._visit_children(node)

    # =========================================================================
    # Import statement visitors
    # =========================================================================

    def visit_import_statement(self, node: Any) -> None:
        """
        Visit ES6 import statement.

        Handles:
        - import defaultExport from 'module'
        - import { named } from 'module'
        - import { named as alias } from 'module'
        - import * as namespace from 'module'
        - import 'module' (side-effect only)
        - import type { Type } from 'module' (TypeScript)
        """
        # Get the module specifier (source)
        source_node = self._get_child_by_field(node, 'source')
        if not source_node:
            source_node = self._get_child_by_type(node, 'string')
        if not source_node:
            return

        module_specifier = self._get_string_value(source_node)

        # Check if type-only import (TypeScript)
        is_type_only = self._has_child_type(node, 'type')

        # Process import clause
        import_clause = self._get_child_by_type(node, 'import_clause')
        if import_clause:
            self._process_import_clause(import_clause, module_specifier, is_type_only)

        # Create IMPORTS edge from module to imported module
        if self._module_node_id:
            resolved_path = self.import_resolver.module_resolver.resolve(module_specifier) if self.import_resolver.module_resolver else None
            if resolved_path:
                target_qname = resolved_path
            else:
                target_qname = module_specifier

            target_node = self.node_builder.external_node(target_qname)
            self.edge_builder.add_import_edge(
                self._module_node_id,
                target_node.id,
                import_kind="module",
                is_type_only=is_type_only,
            )

    def _process_import_clause(
        self,
        import_clause: Any,
        module_specifier: str,
        is_type_only: bool
    ) -> None:
        """Process the import clause to extract imported names."""
        for child in import_clause.children:
            if child.type == 'identifier':
                # Default import: import foo from 'module'
                local_name = self._get_text(child)
                self.import_resolver.add_es6_import(
                    local_name=local_name,
                    original_name='default',
                    module_specifier=module_specifier,
                    is_default=True,
                    is_type_only=is_type_only,
                )

            elif child.type == 'namespace_import':
                # Namespace import: import * as foo from 'module'
                alias_node = self._get_child_by_type(child, 'identifier')
                if alias_node:
                    local_name = self._get_text(alias_node)
                    self.import_resolver.add_es6_import(
                        local_name=local_name,
                        original_name='*',
                        module_specifier=module_specifier,
                        is_namespace=True,
                        is_type_only=is_type_only,
                    )

            elif child.type == 'named_imports':
                # Named imports: import { foo, bar as baz } from 'module'
                self._process_named_imports(child, module_specifier, is_type_only)

    def _process_named_imports(
        self,
        named_imports: Any,
        module_specifier: str,
        is_type_only: bool
    ) -> None:
        """Process named imports like { foo, bar as baz }."""
        for specifier in self._get_children_by_type(named_imports, 'import_specifier'):
            name_node = self._get_child_by_field(specifier, 'name')
            alias_node = self._get_child_by_field(specifier, 'alias')

            if name_node:
                original_name = self._get_text(name_node)
                local_name = self._get_text(alias_node) if alias_node else original_name

                # Check for type keyword in specifier
                specifier_type_only = is_type_only or self._has_child_type(specifier, 'type')

                self.import_resolver.add_es6_import(
                    local_name=local_name,
                    original_name=original_name,
                    module_specifier=module_specifier,
                    is_type_only=specifier_type_only,
                )

    # =========================================================================
    # Export statement visitors
    # =========================================================================

    def visit_export_statement(self, node: Any) -> None:
        """
        Visit ES6 export statement.

        Handles:
        - export { foo, bar }
        - export { foo as bar }
        - export { foo } from './module'
        - export * from './module'
        - export default expression
        - export const/let/var/function/class
        """
        # Check for re-export: export ... from 'module'
        source_node = self._get_child_by_field(node, 'source')
        if not source_node:
            source_node = self._get_child_by_type(node, 'string')

        # Check for default export
        has_default = self._has_child_type(node, 'default')

        # Check for type-only export
        is_type_only = self._has_child_type(node, 'type')

        if source_node:
            # Re-export pattern
            module_specifier = self._get_string_value(source_node)
            self._process_reexport(node, module_specifier, is_type_only)
        elif has_default:
            # Default export
            self._process_default_export(node)
        else:
            # Direct export (inline or clause)
            self._process_direct_export(node, is_type_only)

        # Process any declaration within export statement
        declaration = self._get_child_by_field(node, 'declaration')
        if declaration:
            # Mark this as exported before visiting
            name = self._get_identifier_name(declaration)
            if name:
                if has_default:
                    self._default_export_name = name
                else:
                    self._exported_names.add(name)
            # Visit the declaration
            self._visit_node(declaration)

        # Also check for value in default exports
        value = self._get_child_by_field(node, 'value')
        if value:
            self._visit_node(value)

    def _process_reexport(
        self,
        node: Any,
        module_specifier: str,
        is_type_only: bool
    ) -> None:
        """Process re-export statements."""
        # Re-exports create a real cross-file dependency: this file depends on
        # the source module. Create an IMPORTS edge so the dependency graph
        # captures this relationship for incremental reindexing.
        if self._module_node_id:
            resolved = self.import_resolver.module_resolver.resolve(module_specifier) if self.import_resolver.module_resolver else None
            target_qname = resolved or module_specifier
            target_node = self.node_builder.external_node(target_qname)
            self.edge_builder.add_import_edge(
                self._module_node_id,
                target_node.id,
                import_kind="reexport",
                is_type_only=is_type_only,
            )

        # Check for namespace re-export: export * from './module'
        if self._has_child_type(node, '*') or self._has_child_type(node, 'namespace_export'):
            self.export_tracker.add_reexport_all(module_specifier)

            # Create EXPORTS edge
            if self._module_node_id:
                resolved = self.import_resolver.module_resolver.resolve(module_specifier) if self.import_resolver.module_resolver else None
                target_qname = resolved or module_specifier
                target_node = self.node_builder.external_node(target_qname)
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    target_node.id,
                    export_kind="namespace",
                    is_reexport=True,
                )
            return

        # Named re-exports: export { foo, bar } from './module'
        export_clause = self._get_child_by_type(node, 'export_clause')
        if export_clause:
            for specifier in self._get_children_by_type(export_clause, 'export_specifier'):
                name_node = self._get_child_by_field(specifier, 'name')
                alias_node = self._get_child_by_field(specifier, 'alias')

                if name_node:
                    local_name = self._get_text(name_node)
                    exported_name = self._get_text(alias_node) if alias_node else local_name

                    self.export_tracker.add_reexport(
                        exported_name=exported_name,
                        source_module=module_specifier,
                        local_name=local_name,
                        is_type_only=is_type_only,
                    )

    def _process_default_export(self, node: Any) -> None:
        """Process default export statement."""
        # Find what's being exported
        declaration = self._get_child_by_field(node, 'declaration')
        value = self._get_child_by_field(node, 'value')

        exported = declaration or value
        if exported:
            name = self._get_identifier_name(exported)
            if name:
                self.export_tracker.add_export(
                    name='default',
                    node_info=None,  # Will be linked later
                    is_default=True,
                    local_name=name,
                )
                self._default_export_name = name
            elif exported.type == 'identifier':
                # export default someVariable
                name = self._get_text(exported)
                self.export_tracker.add_export(
                    name='default',
                    node_info=None,
                    is_default=True,
                    local_name=name,
                )
                self._default_export_name = name

    def _process_direct_export(self, node: Any, is_type_only: bool) -> None:
        """Process direct exports (non-re-export)."""
        # Export clause: export { foo, bar }
        export_clause = self._get_child_by_type(node, 'export_clause')
        if export_clause:
            for specifier in self._get_children_by_type(export_clause, 'export_specifier'):
                name_node = self._get_child_by_field(specifier, 'name')
                alias_node = self._get_child_by_field(specifier, 'alias')

                if name_node:
                    local_name = self._get_text(name_node)
                    exported_name = self._get_text(alias_node) if alias_node else local_name

                    self.export_tracker.add_export(
                        name=exported_name,
                        node_info=None,  # Will be linked later
                        is_default=False,
                        local_name=local_name,
                        is_type_only=is_type_only,
                    )
                    self._exported_names.add(local_name)

    # =========================================================================
    # Function visitors
    # =========================================================================

    def visit_function_declaration(self, node: Any) -> None:
        """Visit function declaration."""
        self._process_function(node, is_declaration=True)

    def visit_function_expression(self, node: Any) -> None:
        """Visit function expression (anonymous or named)."""
        self._process_function(node, is_declaration=False)

    def visit_arrow_function(self, node: Any) -> None:
        """Visit arrow function expression."""
        self._process_function(node, is_arrow=True)

    def visit_generator_function(self, node: Any) -> None:
        """Visit generator function expression."""
        self._process_function(node, is_generator=True)

    def visit_generator_function_declaration(self, node: Any) -> None:
        """Visit generator function declaration."""
        self._process_function(node, is_declaration=True, is_generator=True)

    def _process_function(
        self,
        node: Any,
        is_declaration: bool = False,
        is_arrow: bool = False,
        is_generator: bool = False,
    ) -> None:
        """Process a function node and create function entity."""
        # Get function name
        name = self._get_identifier_name(node)

        # For arrow functions assigned to variables, check parent
        if not name and is_arrow:
            parent = node.parent
            if parent and parent.type == 'variable_declarator':
                name = self._get_identifier_name(parent)

        # Skip anonymous functions that aren't assigned
        if not name:
            # Still visit body for call expressions
            body = self._get_child_by_field(node, 'body')
            if body:
                self._visit_children(body)
            return

        # Check for async
        is_async = self._has_child_type(node, 'async')

        # Build qualified name
        qname = self._build_qualified_name(name)

        # Check if this is a React component
        is_react_component, component_type = self._is_react_component(node, name)

        # Get parameters
        params = self._get_function_parameters(node)

        # Get return type (TypeScript)
        return_type = self._get_return_type_annotation(node)

        # Get docstring
        docstring = self._get_docstring(node)

        # Create function node
        metadata = {
            'is_async': is_async,
            'is_generator': is_generator,
            'is_arrow': is_arrow,
            'parameters': params,
        }
        if return_type:
            metadata['return_type'] = return_type
        if is_react_component:
            metadata['is_react_component'] = True
            metadata['component_type'] = component_type

        func_node = self.node_builder.mk_node(
            kind=NodeKind.FUNCTION,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(func_node)

        # Run issue detectors
        self._detect_issues(node, func_node)

        # Add DECLARES edge from module
        if self._module_node_id:
            self.edge_builder.add_edge(
                self._module_node_id,
                func_node.id,
                EdgeType.DECLARES,
            )

        # Track export
        if self._is_exported(node) or name in self._exported_names:
            self.export_tracker.add_export(name, func_node, is_default=False)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    func_node.id,
                    is_default=False,
                )
        if self._is_default_exported(node) or name == self._default_export_name:
            self.export_tracker.add_export('default', func_node, is_default=True, local_name=name)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    func_node.id,
                    is_default=True,
                )

        # Add content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            owner_id=func_node.id,
            owner_kind=NodeKind.FUNCTION,
            owner_qname=qname,
            file=str(self.relative_file_path),
            code=code,
            docstring=docstring or "",
        )

        # Visit function body with scope
        old_function_id = self._current_function_id
        self._current_function_id = func_node.id
        self.scope_stack.append(name)

        body = self._get_child_by_field(node, 'body')
        if body:
            self._visit_children(body)

        self.scope_stack.pop()
        self._current_function_id = old_function_id

    def _get_function_parameters(self, node: Any) -> List[Dict[str, Any]]:
        """Extract function parameters."""
        params = []
        params_node = self._get_child_by_field(node, 'parameters')
        if not params_node:
            params_node = self._get_child_by_type(node, 'formal_parameters')

        if params_node:
            for child in params_node.children:
                if child.type in ('identifier', 'required_parameter', 'optional_parameter', 'rest_parameter'):
                    param_info = self._extract_parameter_info(child)
                    if param_info:
                        params.append(param_info)

        return params

    def _extract_parameter_info(self, param_node: Any) -> Optional[Dict[str, Any]]:
        """Extract information about a single parameter."""
        if param_node.type == 'identifier':
            return {'name': self._get_text(param_node)}

        name_node = self._get_child_by_field(param_node, 'pattern')
        if not name_node:
            name_node = self._get_child_by_type(param_node, 'identifier')

        if not name_node:
            return None

        name = self._get_text(name_node)
        param_info = {'name': name}

        # Check for type annotation
        type_node = self._get_child_by_field(param_node, 'type')
        if type_node:
            param_info['type'] = self._get_text(type_node)

        # Check for optional
        if param_node.type == 'optional_parameter':
            param_info['optional'] = True

        # Check for rest parameter
        if param_node.type == 'rest_parameter':
            param_info['rest'] = True

        # Check for default value
        default_node = self._get_child_by_field(param_node, 'value')
        if default_node:
            param_info['has_default'] = True

        return param_info

    def _get_return_type_annotation(self, node: Any) -> Optional[str]:
        """Get return type annotation from function."""
        return_type = self._get_child_by_field(node, 'return_type')
        if return_type:
            # Skip the colon
            type_node = None
            for child in return_type.children:
                if child.type != ':':
                    type_node = child
                    break
            if type_node:
                return self._get_text(type_node)
        return None

    def _is_react_component(self, node: Any, name: str) -> Tuple[bool, str]:
        """
        Detect if a function is a React component.

        Returns:
            Tuple of (is_component, component_type)
        """
        # Must have PascalCase name
        if not name or not name[0].isupper():
            return (False, '')

        # Check if it returns JSX
        body = self._get_child_by_field(node, 'body')
        if body and self._contains_jsx_return(body):
            return (True, 'functional')

        # Check for React.FC type annotation (TypeScript)
        return_type = self._get_return_type_annotation(node)
        if return_type and any(t in return_type for t in ['FC', 'FunctionComponent', 'React.FC', 'JSX.Element', 'ReactElement']):
            return (True, 'functional')

        return (False, '')

    def _contains_jsx_return(self, body: Any) -> bool:
        """Check if function body contains a JSX return."""
        jsx_types = {'jsx_element', 'jsx_fragment', 'jsx_self_closing_element'}

        def has_jsx(n: Any) -> bool:
            if n.type in jsx_types:
                return True
            for child in n.children:
                if has_jsx(child):
                    return True
            return False

        # For arrow function with expression body (implicit return)
        if body.type in jsx_types:
            return True

        # Check return statements
        for child in body.children:
            if child.type == 'return_statement':
                if has_jsx(child):
                    return True
            # Recursively check nested blocks
            elif child.type in ('if_statement', 'switch_statement', 'try_statement'):
                if has_jsx(child):
                    return True

        return has_jsx(body)

    # =========================================================================
    # Class visitors
    # =========================================================================

    def visit_class_declaration(self, node: Any) -> None:
        """Visit class declaration."""
        self._process_class(node)

    def visit_class(self, node: Any) -> None:
        """Visit class expression."""
        self._process_class(node)

    def _process_class(self, node: Any) -> None:
        """Process a class node and create class entity."""
        name = self._get_identifier_name(node)

        # For class expressions assigned to variables
        if not name:
            parent = node.parent
            if parent and parent.type == 'variable_declarator':
                name = self._get_identifier_name(parent)

        if not name:
            # Anonymous class, skip
            self._visit_children(node)
            return

        # Build qualified name
        qname = self._build_qualified_name(name)

        # Check if it's a React class component
        is_react_component, component_type = self._is_react_class_component(node)

        # Get docstring
        docstring = self._get_docstring(node)

        # Create class node
        metadata = {}
        if is_react_component:
            metadata['is_react_component'] = True
            metadata['component_type'] = component_type

        class_node = self.node_builder.mk_node(
            kind=NodeKind.CLASS,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(class_node)

        # Run issue detectors
        self._detect_issues(node, class_node)

        # Process decorators on the class
        self._process_decorators(node, class_node)

        # Add DECLARES edge from module
        if self._module_node_id:
            self.edge_builder.add_edge(
                self._module_node_id,
                class_node.id,
                EdgeType.DECLARES,
            )

        # Process inheritance (extends)
        self._process_class_heritage(node, class_node)

        # Track export
        if self._is_exported(node) or name in self._exported_names:
            self.export_tracker.add_export(name, class_node, is_default=False)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    class_node.id,
                    is_default=False,
                )
        if self._is_default_exported(node) or name == self._default_export_name:
            self.export_tracker.add_export('default', class_node, is_default=True, local_name=name)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    class_node.id,
                    is_default=True,
                )

        # Add content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            owner_id=class_node.id,
            owner_kind=NodeKind.CLASS,
            owner_qname=qname,
            file=str(self.relative_file_path),
            code=code,
            docstring=docstring or "",
        )

        # Visit class body with scope
        old_class_id = self._current_class_id
        self._current_class_id = class_node.id
        self.scope_stack.append(name)

        body = self._get_child_by_field(node, 'body')
        if body:
            self._process_class_body(body, class_node)

        self.scope_stack.pop()
        self._current_class_id = old_class_id

    def _process_class_heritage(self, node: Any, class_node: NodeInfo) -> None:
        """Process class extends and implements clauses."""
        # Check for extends clause (class_heritage -> extends_clause)
        heritage = self._get_child_by_type(node, 'class_heritage')
        if heritage:
            # Process extends
            extends_clause = self._get_child_by_type(heritage, 'extends_clause')
            if extends_clause:
                # Get the type being extended
                for child in extends_clause.children:
                    if child.type in ('identifier', 'member_expression', 'generic_type'):
                        base_name = self._get_text(child)
                        # Try to resolve through imports
                        resolved = self.import_resolver.resolve(base_name.split('.')[0])
                        if resolved:
                            target_qname = resolved
                        else:
                            target_qname = base_name

                        target_node = self.node_builder.external_node(target_qname)
                        self.edge_builder.add_inheritance_edge(
                            class_node.id,
                            target_node.id,
                            is_interface=False,
                        )
                        break

            # Process implements (TypeScript)
            implements_clause = self._get_child_by_type(heritage, 'implements_clause')
            if implements_clause:
                for child in implements_clause.children:
                    if child.type in ('identifier', 'member_expression', 'generic_type', 'type_identifier'):
                        iface_name = self._get_text(child)
                        resolved = self.import_resolver.resolve(iface_name.split('.')[0])
                        target_qname = resolved if resolved else iface_name

                        target_node = self.node_builder.external_node(target_qname)
                        self.edge_builder.add_inheritance_edge(
                            class_node.id,
                            target_node.id,
                            is_interface=True,
                        )

    def _is_react_class_component(self, node: Any) -> Tuple[bool, str]:
        """Check if class is a React component."""
        heritage = self._get_child_by_type(node, 'class_heritage')
        if heritage:
            extends_clause = self._get_child_by_type(heritage, 'extends_clause')
            if extends_clause:
                base_text = self._get_text(extends_clause)
                if any(c in base_text for c in ['Component', 'PureComponent', 'React.Component', 'React.PureComponent']):
                    return (True, 'class')
        return (False, '')

    def _process_class_body(self, body: Any, class_node: NodeInfo) -> None:
        """Process class body members."""
        for child in body.children:
            if child.type == 'method_definition':
                self._process_method(child, class_node)
            elif child.type in ('public_field_definition', 'property_definition', 'field_definition'):
                self._process_property(child, class_node)
            elif child.type == 'constructor_signature':
                # TypeScript constructor signature
                pass
            else:
                # Visit other nodes (for nested calls, etc.)
                self._visit_node(child)

    def _process_method(self, node: Any, class_node: NodeInfo) -> None:
        """Process a class method."""
        name = self._get_identifier_name(node)
        if not name:
            return

        # Check for special methods
        is_constructor = name == 'constructor'
        is_static = self._has_child_type(node, 'static')
        is_async = self._has_child_type(node, 'async')
        is_getter = self._has_child_type(node, 'get')
        is_setter = self._has_child_type(node, 'set')

        # Build qualified name
        qname = self._build_qualified_name(name)

        # Get parameters
        params = self._get_function_parameters(node)

        # Get return type
        return_type = self._get_return_type_annotation(node)

        # Get docstring
        docstring = self._get_docstring(node)

        # Create method node
        metadata = {
            'is_static': is_static,
            'is_async': is_async,
            'is_getter': is_getter,
            'is_setter': is_setter,
            'is_constructor': is_constructor,
            'parameters': params,
        }
        if return_type:
            metadata['return_type'] = return_type

        method_node = self.node_builder.mk_node(
            kind=NodeKind.METHOD,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(method_node)

        # Run issue detectors
        self._detect_issues(node, method_node)

        # Process decorators on the method (siblings in class_body)
        self._process_sibling_decorators(node, method_node)
        self._process_decorators(node, method_node)

        # Add MEMBER_OF edge
        self.edge_builder.add_member_edge(
            class_node.id,
            method_node.id,
            member_kind='method',
        )

        # Add content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            owner_id=method_node.id,
            owner_kind=NodeKind.METHOD,
            owner_qname=qname,
            file=str(self.relative_file_path),
            code=code,
            docstring=docstring or "",
        )

        # Visit method body
        old_function_id = self._current_function_id
        self._current_function_id = method_node.id
        self.scope_stack.append(name)

        body = self._get_child_by_field(node, 'body')
        if body:
            self._visit_children(body)

        self.scope_stack.pop()
        self._current_function_id = old_function_id

    def _process_property(self, node: Any, class_node: NodeInfo) -> None:
        """Process a class property/field."""
        name = self._get_identifier_name(node)
        if not name:
            return

        is_static = self._has_child_type(node, 'static')
        is_readonly = self._has_child_type(node, 'readonly')

        # Get type annotation
        type_annotation = None
        type_node = self._get_child_by_field(node, 'type')
        if type_node:
            type_annotation = self._get_text(type_node)

        # Build qualified name
        qname = self._build_qualified_name(name)

        metadata = {
            'is_static': is_static,
            'is_readonly': is_readonly,
        }
        if type_annotation:
            metadata['type'] = type_annotation

        prop_node = self.node_builder.mk_node(
            kind=NodeKind.PROPERTY,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(prop_node)

        # Process decorators on the property (siblings in class_body)
        self._process_sibling_decorators(node, prop_node)
        self._process_decorators(node, prop_node)

        # Add MEMBER_OF edge
        self.edge_builder.add_member_edge(
            class_node.id,
            prop_node.id,
            member_kind='property',
        )

    # =========================================================================
    # Variable declaration visitors
    # =========================================================================

    def visit_lexical_declaration(self, node: Any) -> None:
        """Visit let/const declaration."""
        self._process_variable_declaration(node)

    def visit_variable_declaration(self, node: Any) -> None:
        """Visit var declaration."""
        self._process_variable_declaration(node)

    def _process_variable_declaration(self, node: Any) -> None:
        """Process variable declarations (const/let/var)."""
        # Only track module-level variables
        if self.scope_stack:
            # Inside function/class, just visit for calls
            self._visit_children(node)
            return

        # Determine declaration kind (const/let/var)
        kind_text = None
        for child in node.children:
            if child.type in ('const', 'let', 'var'):
                kind_text = child.type
                break

        is_const = kind_text == 'const'

        # Process each declarator
        for declarator in self._get_children_by_type(node, 'variable_declarator'):
            self._process_variable_declarator(declarator, is_const)

    def _process_variable_declarator(self, node: Any, is_const: bool) -> None:
        """Process a single variable declarator."""
        name_node = self._get_child_by_field(node, 'name')
        if not name_node:
            return

        # Handle destructuring patterns
        if name_node.type in ('object_pattern', 'array_pattern'):
            # For destructuring, we could extract individual names
            # For now, skip complex patterns
            value = self._get_child_by_field(node, 'value')
            if value:
                self._visit_node(value)
            return

        name = self._get_text(name_node)
        if not name:
            return

        # Get type annotation
        type_annotation = None
        type_node = self._get_child_by_field(node, 'type')
        if type_node:
            type_annotation = self._get_text(type_node)

        # Build qualified name
        qname = self._build_qualified_name(name)

        # Determine if this is a constant (primitive const)
        value_node = self._get_child_by_field(node, 'value')
        is_primitive_const = is_const and value_node and value_node.type in (
            'number', 'string', 'true', 'false', 'null'
        )

        # Check if value is a function (arrow function or function expression)
        is_function_value = value_node and value_node.type in ('arrow_function', 'function', 'function_expression')

        if is_function_value:
            # Process as function instead
            self._visit_node(value_node)
            return

        # Create variable/constant node
        node_kind = NodeKind.CONSTANT if is_primitive_const else NodeKind.VARIABLE

        metadata = {'is_const': is_const}
        if type_annotation:
            metadata['type'] = type_annotation

        var_node = self.node_builder.mk_node(
            kind=node_kind,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(var_node)

        # Add DECLARES edge from module
        if self._module_node_id:
            self.edge_builder.add_edge(
                self._module_node_id,
                var_node.id,
                EdgeType.DECLARES,
            )

        # Track export
        parent = node.parent
        if parent and parent.type == 'export_statement':
            self.export_tracker.add_export(name, var_node, is_default=False)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    var_node.id,
                    is_default=False,
                )
        elif name in self._exported_names:
            self.export_tracker.add_export(name, var_node, is_default=False)
        if name == self._default_export_name:
            self.export_tracker.add_export('default', var_node, is_default=True, local_name=name)

        # Visit value for any function calls within
        if value_node:
            self._visit_node(value_node)

    # =========================================================================
    # Call expression visitors
    # =========================================================================

    def visit_call_expression(self, node: Any) -> None:
        """Visit function call expression."""
        function_node = self._get_child_by_field(node, 'function')
        if not function_node:
            self._visit_children(node)
            return

        callee_text = self._get_text(function_node)

        # Check for dynamic import
        if callee_text == 'import':
            self._process_dynamic_import(node)
            return

        # Check for require (CommonJS)
        if callee_text == 'require':
            self._process_require_call(node)
            return

        # Regular function call
        self._process_regular_call(node, function_node)

        # Visit arguments for nested calls
        args_node = self._get_child_by_field(node, 'arguments')
        if args_node:
            self._visit_children(args_node)

    def visit_new_expression(self, node: Any) -> None:
        """Visit new expression (constructor call)."""
        constructor_node = self._get_child_by_field(node, 'constructor')
        if not constructor_node:
            self._visit_children(node)
            return

        constructor_name = self._get_text(constructor_node)

        # Try to resolve the constructor
        resolved = self.import_resolver.resolve(constructor_name.split('.')[0])
        if resolved:
            if '.' in constructor_name:
                # Handle member access like new Foo.Bar()
                target_qname = f"{resolved}.{'.'.join(constructor_name.split('.')[1:])}"
            else:
                target_qname = resolved
        else:
            target_qname = constructor_name

        target_node = self.node_builder.external_node(target_qname)

        # Create INSTANTIATES edge
        source_id = self._get_current_scope_node_id()
        if source_id:
            self.edge_builder.add_call_edge(
                source_id,
                target_node.id,
                is_constructor=True,
            )

        # Visit arguments
        args_node = self._get_child_by_field(node, 'arguments')
        if args_node:
            self._visit_children(args_node)

    def _process_regular_call(self, node: Any, function_node: Any) -> None:
        """Process a regular function call."""
        callee_text = self._get_text(function_node)

        # Skip built-in functions we don't want to track
        if callee_text in ('console.log', 'console.error', 'console.warn', 'console.info'):
            return

        # Try to resolve the callee
        first_part = callee_text.split('.')[0]
        resolved = self.import_resolver.resolve(first_part)

        if resolved:
            if '.' in callee_text:
                # Handle member access like foo.bar()
                target_qname = f"{resolved}.{'.'.join(callee_text.split('.')[1:])}"
            else:
                target_qname = resolved
        elif first_part in self.node_builder.symbol_table:
            # Local symbol
            target_qname = self.node_builder.symbol_table[first_part].qname
            if '.' in callee_text:
                target_qname = f"{target_qname}.{'.'.join(callee_text.split('.')[1:])}"
        else:
            target_qname = callee_text

        target_node = self.node_builder.external_node(target_qname)

        # Create CALLS edge
        source_id = self._get_current_scope_node_id()
        if source_id:
            # Check if it's an async call (await)
            is_async = node.parent and node.parent.type == 'await_expression'
            self.edge_builder.add_call_edge(
                source_id,
                target_node.id,
                is_async=is_async,
            )

    def _process_dynamic_import(self, node: Any) -> None:
        """Process dynamic import() call."""
        args_node = self._get_child_by_field(node, 'arguments')
        if not args_node:
            return

        # Get the module specifier (first argument)
        for child in args_node.children:
            if child.type == 'string':
                module_specifier = self._get_string_value(child)
                self.import_resolver.add_dynamic_import(module_specifier)

                # Create IMPORTS edge with dynamic flag
                if self._module_node_id:
                    resolved = self.import_resolver.module_resolver.resolve(module_specifier) if self.import_resolver.module_resolver else None
                    target_qname = resolved or module_specifier
                    target_node = self.node_builder.external_node(target_qname)
                    self.edge_builder.add_import_edge(
                        self._module_node_id,
                        target_node.id,
                        import_kind="dynamic",
                        is_dynamic=True,
                    )
                break

    def _process_require_call(self, node: Any) -> None:
        """Process CommonJS require() call."""
        args_node = self._get_child_by_field(node, 'arguments')
        if not args_node:
            return

        # Get the module specifier
        for child in args_node.children:
            if child.type == 'string':
                module_specifier = self._get_string_value(child)

                # Find the variable name this is assigned to
                parent = node.parent
                local_name = None
                if parent and parent.type == 'variable_declarator':
                    name_node = self._get_child_by_field(parent, 'name')
                    if name_node and name_node.type == 'identifier':
                        local_name = self._get_text(name_node)
                    elif name_node and name_node.type == 'object_pattern':
                        # Destructured require: const { foo } = require('module')
                        for prop in self._get_children_by_type(name_node, 'shorthand_property_identifier_pattern'):
                            prop_name = self._get_text(prop)
                            self.import_resolver.add_commonjs_import(
                                local_name=prop_name,
                                module_specifier=module_specifier,
                                destructured_name=prop_name,
                            )
                        for prop in self._get_children_by_type(name_node, 'pair_pattern'):
                            key_node = self._get_child_by_field(prop, 'key')
                            value_node = self._get_child_by_field(prop, 'value')
                            if key_node and value_node:
                                original = self._get_text(key_node)
                                local = self._get_text(value_node)
                                self.import_resolver.add_commonjs_import(
                                    local_name=local,
                                    module_specifier=module_specifier,
                                    destructured_name=original,
                                )
                        # Create IMPORTS edge for dependency tracking
                        # (must not skip this — the dependency graph needs it)
                        if self._module_node_id:
                            resolved = self.import_resolver.module_resolver.resolve(module_specifier) if self.import_resolver.module_resolver else None
                            target_qname = resolved or module_specifier
                            target_node = self.node_builder.external_node(target_qname)
                            self.edge_builder.add_import_edge(
                                self._module_node_id,
                                target_node.id,
                                import_kind="commonjs",
                            )
                        return

                if local_name:
                    self.import_resolver.add_commonjs_import(
                        local_name=local_name,
                        module_specifier=module_specifier,
                    )

                # Create IMPORTS edge
                if self._module_node_id:
                    resolved = self.import_resolver.module_resolver.resolve(module_specifier) if self.import_resolver.module_resolver else None
                    target_qname = resolved or module_specifier
                    target_node = self.node_builder.external_node(target_qname)
                    self.edge_builder.add_import_edge(
                        self._module_node_id,
                        target_node.id,
                        import_kind="commonjs",
                    )
                break

    # =========================================================================
    # JSX visitors
    # =========================================================================

    def visit_jsx_element(self, node: Any) -> None:
        """Visit JSX element: <Component>children</Component>."""
        opening = self._get_child_by_type(node, 'jsx_opening_element')
        if opening:
            self._process_jsx_tag(opening)

        # Visit children for nested JSX/expressions
        self._visit_children(node)

    def visit_jsx_self_closing_element(self, node: Any) -> None:
        """Visit self-closing JSX element: <Component />."""
        self._process_jsx_tag(node)

        # Visit children (attributes may contain expressions)
        self._visit_children(node)

    def _process_jsx_tag(self, node: Any) -> None:
        """Process JSX tag to create USES edge for components."""
        # Get tag name
        name_node = self._get_child_by_field(node, 'name')
        if not name_node:
            name_node = self._get_child_by_type(node, 'identifier')
        if not name_node:
            name_node = self._get_child_by_type(node, 'member_expression')

        if not name_node:
            return

        tag_name = self._get_text(name_node)

        # Only track component references (PascalCase)
        if not tag_name or not tag_name[0].isupper():
            return

        # Try to resolve the component
        first_part = tag_name.split('.')[0]
        resolved = self.import_resolver.resolve(first_part)

        if resolved:
            if '.' in tag_name:
                target_qname = f"{resolved}.{'.'.join(tag_name.split('.')[1:])}"
            else:
                target_qname = resolved
        else:
            target_qname = tag_name

        target_node = self.node_builder.external_node(target_qname)

        # Create USES edge
        source_id = self._get_current_scope_node_id()
        if source_id:
            self.edge_builder.add_uses_edge(
                source_id,
                target_node.id,
                usage_kind='jsx',
            )

    def visit_jsx_expression(self, node: Any) -> None:
        """Visit JSX expression: {expression}."""
        self._visit_children(node)

    # =========================================================================
    # Expression statement visitor
    # =========================================================================

    def visit_expression_statement(self, node: Any) -> None:
        """Visit expression statement."""
        self._visit_children(node)

    # =========================================================================
    # Assignment expression (for module.exports)
    # =========================================================================

    def visit_assignment_expression(self, node: Any) -> None:
        """Visit assignment expression (handles module.exports)."""
        left = self._get_child_by_field(node, 'left')
        right = self._get_child_by_field(node, 'right')

        if left and left.type == 'member_expression':
            object_node = self._get_child_by_field(left, 'object')
            property_node = self._get_child_by_field(left, 'property')

            if object_node and property_node:
                object_name = self._get_text(object_node)
                property_name = self._get_text(property_node)

                # module.exports = ...
                if object_name == 'module' and property_name == 'exports':
                    # This is a default export in CommonJS
                    if right:
                        name = self._get_identifier_name(right)
                        if name:
                            self._default_export_name = name
                        self._visit_node(right)
                    return

                # exports.foo = ...
                if object_name == 'exports':
                    self._exported_names.add(property_name)
                    if right:
                        self._visit_node(right)
                    return

        # Visit right side for any calls
        if right:
            self._visit_node(right)

    # =========================================================================
    # TypeScript-specific visitors (Phase 4)
    # =========================================================================

    def visit_interface_declaration(self, node: Any) -> None:
        """
        Visit TypeScript interface declaration.

        Handles:
        - interface Foo { ... }
        - interface Foo<T> extends Bar, Baz { ... }
        - export interface Foo { ... }
        """
        # Tree-sitter uses 'type_identifier' for interface name
        name = self._get_ts_type_name(node)
        if not name:
            return

        qname = self._build_qualified_name(name)

        # Extract generic type parameters
        type_params = self._get_type_parameters(node)

        # Get docstring
        docstring = self._get_docstring(node)

        # Create interface node
        metadata = {}
        if type_params:
            metadata['type_parameters'] = type_params

        interface_node = self.node_builder.mk_node(
            kind=NodeKind.INTERFACE,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(interface_node)

        # Add DECLARES edge from current scope
        scope_id = self._get_current_scope_node_id()
        if scope_id:
            self.edge_builder.add_edge(
                scope_id,
                interface_node.id,
                EdgeType.DECLARES,
            )

        # Process extends clause (interfaces can extend other interfaces)
        extends_clause = self._get_child_by_type(node, 'extends_type_clause')
        if extends_clause:
            for child in extends_clause.children:
                if child.type in ('type_identifier', 'generic_type', 'member_expression'):
                    base_name = self._get_text(child)
                    # Strip generic args for resolution: Foo<T> -> Foo
                    base_simple = base_name.split('<')[0].strip()
                    resolved = self.import_resolver.resolve(base_simple.split('.')[0])
                    target_qname = resolved if resolved else base_simple

                    target_node = self.node_builder.external_node(target_qname)
                    self.edge_builder.add_inheritance_edge(
                        interface_node.id,
                        target_node.id,
                        is_interface=True,
                    )

        # Process interface body members
        body = self._get_child_by_type(node, 'interface_body')
        if body:
            self._process_interface_body(body, interface_node)

        # Track export
        if self._is_exported(node) or name in self._exported_names:
            self.export_tracker.add_export(name, interface_node, is_default=False, is_type_only=True)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    interface_node.id,
                    is_default=False,
                )

        # Add content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            owner_id=interface_node.id,
            owner_kind=NodeKind.INTERFACE,
            owner_qname=qname,
            file=str(self.relative_file_path),
            code=code,
            docstring=docstring or "",
        )

    def _process_interface_body(self, body: Any, interface_node: NodeInfo) -> None:
        """Process interface body members (property and method signatures)."""
        for child in body.children:
            if child.type == 'property_signature':
                self._process_interface_property(child, interface_node)
            elif child.type == 'method_signature':
                self._process_interface_method(child, interface_node)
            elif child.type == 'call_signature':
                # Callable interface: interface Foo { (x: number): string }
                pass
            elif child.type == 'construct_signature':
                # Newable interface: interface Foo { new(): Bar }
                pass
            elif child.type == 'index_signature':
                # Index signature: interface Foo { [key: string]: any }
                pass

    def _process_interface_property(self, node: Any, interface_node: NodeInfo) -> None:
        """Process a property signature within an interface."""
        name_node = self._get_child_by_type(node, 'property_identifier')
        if not name_node:
            return

        name = self._get_text(name_node)
        qname = f"{interface_node.qname}.{name}"

        is_readonly = self._has_child_type(node, 'readonly')
        is_optional = self._has_child_type(node, '?')

        type_annotation = None
        type_ann_node = self._get_child_by_type(node, 'type_annotation')
        if type_ann_node:
            type_annotation = self._get_text(type_ann_node).lstrip(': ')

        metadata = {
            'is_readonly': is_readonly,
            'is_optional': is_optional,
        }
        if type_annotation:
            metadata['type'] = type_annotation

        prop_node = self.node_builder.mk_node(
            kind=NodeKind.PROPERTY,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(prop_node)

        self.edge_builder.add_member_edge(
            interface_node.id,
            prop_node.id,
            member_kind='property',
        )

    def _process_interface_method(self, node: Any, interface_node: NodeInfo) -> None:
        """Process a method signature within an interface."""
        name_node = self._get_child_by_type(node, 'property_identifier')
        if not name_node:
            return

        name = self._get_text(name_node)
        qname = f"{interface_node.qname}.{name}"

        params = self._get_function_parameters(node)
        return_type = self._get_return_type_annotation(node)
        is_optional = self._has_child_type(node, '?')

        metadata = {
            'is_optional': is_optional,
            'parameters': params,
        }
        if return_type:
            metadata['return_type'] = return_type

        method_node = self.node_builder.mk_node(
            kind=NodeKind.METHOD,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(method_node)

        self.edge_builder.add_member_edge(
            interface_node.id,
            method_node.id,
            member_kind='method',
        )

    def visit_type_alias_declaration(self, node: Any) -> None:
        """
        Visit TypeScript type alias declaration.

        Handles:
        - type Foo = string
        - type Result<T, E = Error> = { ok: true; value: T } | { ok: false; error: E }
        - export type Foo = Bar & Baz
        """
        name = self._get_ts_type_name(node)
        if not name:
            return

        qname = self._build_qualified_name(name)

        # Extract generic type parameters
        type_params = self._get_type_parameters(node)

        # Get the underlying type definition
        value_type = self._get_type_alias_value(node)

        # Get docstring
        docstring = self._get_docstring(node)

        # Create type alias node
        metadata = {}
        if type_params:
            metadata['type_parameters'] = type_params
        if value_type:
            metadata['value_type'] = value_type

        type_node = self.node_builder.mk_node(
            kind=NodeKind.TYPE_ALIAS,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(type_node)

        # Add DECLARES edge from current scope
        scope_id = self._get_current_scope_node_id()
        if scope_id:
            self.edge_builder.add_edge(
                scope_id,
                type_node.id,
                EdgeType.DECLARES,
            )

        # Extract type references from the value type
        self._track_type_references(node, type_node)

        # Track export
        if self._is_exported(node) or name in self._exported_names:
            self.export_tracker.add_export(name, type_node, is_default=False, is_type_only=True)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    type_node.id,
                    is_default=False,
                )

        # Add content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            owner_id=type_node.id,
            owner_kind=NodeKind.TYPE_ALIAS,
            owner_qname=qname,
            file=str(self.relative_file_path),
            code=code,
            docstring=docstring or "",
        )

    def _get_type_alias_value(self, node: Any) -> Optional[str]:
        """Get the value type of a type alias (everything after the '=')."""
        # Find the '=' and get everything after it
        found_eq = False
        for child in node.children:
            if child.type == '=':
                found_eq = True
                continue
            if found_eq and child.type != ';':
                return self._get_text(child)
        return None

    def _track_type_references(self, node: Any, owner_node: NodeInfo) -> None:
        """
        Track type_identifier references within a type declaration.

        Creates REFERENCES edges from the owner node to referenced types.
        """
        type_ids = self._collect_type_identifiers(node)
        for type_name in type_ids:
            # Skip built-in / primitive types
            if self.node_builder.is_builtin(type_name):
                continue
            # Skip the type's own type parameters
            if owner_node.metadata.get('type_parameters'):
                param_names = [p['name'] for p in owner_node.metadata['type_parameters']]
                if type_name in param_names:
                    continue

            resolved = self.import_resolver.resolve(type_name)
            target_qname = resolved if resolved else type_name
            target_node = self.node_builder.external_node(target_qname)

            self.edge_builder.add_edge(
                owner_node.id,
                target_node.id,
                EdgeType.REFERENCES,
            )

    def _collect_type_identifiers(self, node: Any) -> List[str]:
        """Recursively collect all type_identifier names within a node."""
        result = []
        if node.type == 'type_identifier':
            result.append(self._get_text(node))
        for child in node.children:
            result.extend(self._collect_type_identifiers(child))
        return result

    def visit_enum_declaration(self, node: Any) -> None:
        """
        Visit TypeScript enum declaration.

        Handles:
        - enum Color { Red, Green, Blue }
        - const enum Direction { Up = 'UP', Down = 'DOWN' }
        - export enum Status { Active, Inactive }
        """
        name_node = self._get_child_by_type(node, 'identifier')
        if not name_node:
            return
        name = self._get_text(name_node)
        if not name:
            return

        qname = self._build_qualified_name(name)

        is_const = self._has_child_type(node, 'const')

        # Get docstring
        docstring = self._get_docstring(node)

        metadata = {}
        if is_const:
            metadata['is_const'] = True

        enum_node = self.node_builder.mk_node(
            kind=NodeKind.ENUM,
            qname=qname,
            name=name,
            node=node,
            **metadata
        )
        self.node_builder.ensure_node(enum_node)

        # Add DECLARES edge from current scope
        scope_id = self._get_current_scope_node_id()
        if scope_id:
            self.edge_builder.add_edge(
                scope_id,
                enum_node.id,
                EdgeType.DECLARES,
            )

        # Process enum body members
        body = self._get_child_by_type(node, 'enum_body')
        if body:
            self._process_enum_body(body, enum_node)

        # Track export
        if self._is_exported(node) or name in self._exported_names:
            self.export_tracker.add_export(name, enum_node, is_default=False)
            if self._module_node_id:
                self.edge_builder.add_export_edge(
                    self._module_node_id,
                    enum_node.id,
                    is_default=False,
                )

        # Add content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            owner_id=enum_node.id,
            owner_kind=NodeKind.ENUM,
            owner_qname=qname,
            file=str(self.relative_file_path),
            code=code,
            docstring=docstring or "",
        )

    def _process_enum_body(self, body: Any, enum_node: NodeInfo) -> None:
        """Process enum body members."""
        for child in body.children:
            member_name = None

            if child.type == 'enum_assignment':
                # Member with explicit value: Up = 'UP'
                prop_id = self._get_child_by_type(child, 'property_identifier')
                if prop_id:
                    member_name = self._get_text(prop_id)

            elif child.type == 'property_identifier':
                # Bare member without assignment: Red
                member_name = self._get_text(child)

            if not member_name:
                continue

            member_qname = f"{enum_node.qname}.{member_name}"

            member_node = self.node_builder.mk_node(
                kind=NodeKind.CONSTANT,
                qname=member_qname,
                name=member_name,
                node=child,
            )
            self.node_builder.ensure_node(member_node)

            self.edge_builder.add_member_edge(
                enum_node.id,
                member_node.id,
                member_kind='enum_member',
            )

    # =========================================================================
    # Namespace visitor
    # =========================================================================

    def visit_internal_module(self, node: Any) -> None:
        """
        Visit TypeScript namespace / internal module declaration.

        Tree-sitter represents `namespace Foo { ... }` as `internal_module`.

        Handles:
        - namespace Foo { ... }
        - namespace A.B.C { ... }  (nested/dotted identifier)
        """
        # Get namespace name — may be 'identifier' or 'nested_identifier'
        name_node = self._get_child_by_type(node, 'identifier')
        nested_name_node = self._get_child_by_type(node, 'nested_identifier')

        if nested_name_node:
            name = self._get_text(nested_name_node)
        elif name_node:
            name = self._get_text(name_node)
        else:
            return

        qname = self._build_qualified_name(name)

        # Get docstring
        docstring = self._get_docstring(node)

        ns_node = self.node_builder.mk_node(
            kind=NodeKind.NAMESPACE,
            qname=qname,
            name=name,
            node=node,
        )
        self.node_builder.ensure_node(ns_node)

        # Add DECLARES edge from current scope
        scope_id = self._get_current_scope_node_id()
        if scope_id:
            self.edge_builder.add_edge(
                scope_id,
                ns_node.id,
                EdgeType.DECLARES,
            )

        # Track export
        if self._is_exported(node) or name in self._exported_names:
            self.export_tracker.add_export(name, ns_node, is_default=False)

        # Add content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            owner_id=ns_node.id,
            owner_kind=NodeKind.NAMESPACE,
            owner_qname=qname,
            file=str(self.relative_file_path),
            code=code,
            docstring=docstring or "",
        )

        # Visit body with namespace in scope
        old_module_node_id = self._module_node_id
        self._module_node_id = ns_node.id
        self.scope_stack.append(name)

        body = self._get_child_by_type(node, 'statement_block')
        if body:
            self._visit_children(body)

        self.scope_stack.pop()
        self._module_node_id = old_module_node_id

    # =========================================================================
    # Decorator visitor
    # =========================================================================

    def _process_decorators(self, node: Any, decorated_node: NodeInfo) -> None:
        """
        Process decorators on a class, method, or property.

        Creates DECORATED_BY edges from the decorated entity to each decorator.

        Tree-sitter places decorators in different locations depending on context:
        - On exported classes: decorators are children of the export_statement
        - On non-exported classes: decorators are children of the class_declaration
        - On class members: decorators are preceding siblings in the class_body

        Args:
            node: The declaration node that may have decorators
            decorated_node: The NodeInfo of the decorated entity
        """
        # Collect decorator nodes from the node itself
        decorator_nodes = self._get_children_by_type(node, 'decorator')

        # Also check parent export_statement for class decorators
        parent = node.parent
        if parent and parent.type == 'export_statement':
            decorator_nodes.extend(self._get_children_by_type(parent, 'decorator'))

        for deco_node in decorator_nodes:
            self._create_decorator_edge(deco_node, decorated_node)

    def _process_sibling_decorators(self, node: Any, decorated_node: NodeInfo) -> None:
        """
        Process decorators that appear as preceding siblings in a class_body.

        In Tree-sitter's TypeScript grammar, decorators on class members appear
        as standalone children of class_body directly before the member node,
        rather than as children of the member node itself.
        """
        if node.prev_sibling and node.prev_sibling.type == 'decorator':
            # Walk backwards collecting all preceding decorator siblings
            decorators = []
            sibling = node.prev_sibling
            while sibling and sibling.type == 'decorator':
                decorators.append(sibling)
                sibling = sibling.prev_sibling

            for deco_node in reversed(decorators):
                self._create_decorator_edge(deco_node, decorated_node)

    def _create_decorator_edge(self, deco_node: Any, decorated_node: NodeInfo) -> None:
        """Create a DECORATED_BY edge from a single decorator AST node."""
        decorator_name = None
        for deco_child in deco_node.children:
            if deco_child.type == 'identifier':
                decorator_name = self._get_text(deco_child)
                break
            elif deco_child.type == 'call_expression':
                func_node = self._get_child_by_field(deco_child, 'function')
                if func_node:
                    decorator_name = self._get_text(func_node)
                break

        if not decorator_name:
            return

        # Resolve decorator
        first_part = decorator_name.split('.')[0]
        resolved = self.import_resolver.resolve(first_part)
        if resolved:
            if '.' in decorator_name:
                target_qname = f"{resolved}.{'.'.join(decorator_name.split('.')[1:])}"
            else:
                target_qname = resolved
        else:
            target_qname = decorator_name

        target_node = self.node_builder.external_node(target_qname)

        self.edge_builder.add_decorator_edge(
            decorated_node.id,
            target_node.id,
        )

    # =========================================================================
    # TypeScript helper methods
    # =========================================================================

    def _get_ts_type_name(self, node: Any) -> Optional[str]:
        """
        Get the name from a TypeScript declaration that uses type_identifier.

        Tree-sitter uses 'type_identifier' (not 'identifier') for interfaces,
        type aliases, and similar TS constructs.
        """
        # Try 'name' field first
        name_node = self._get_child_by_field(node, 'name')
        if name_node:
            return self._get_text(name_node)

        # Try type_identifier
        type_id = self._get_child_by_type(node, 'type_identifier')
        if type_id:
            return self._get_text(type_id)

        # Fallback to identifier
        id_node = self._get_child_by_type(node, 'identifier')
        if id_node:
            return self._get_text(id_node)

        return None

    def _get_type_parameters(self, node: Any) -> List[Dict[str, Any]]:
        """
        Extract generic type parameters from a declaration.

        Returns a list of parameter dicts, e.g.:
        [{'name': 'T'}, {'name': 'E', 'default': 'Error'}]
        """
        params_node = self._get_child_by_type(node, 'type_parameters')
        if not params_node:
            return []

        result = []
        for child in params_node.children:
            if child.type == 'type_parameter':
                tp_info = {}
                tp_name = self._get_child_by_type(child, 'type_identifier')
                if tp_name:
                    tp_info['name'] = self._get_text(tp_name)

                # Check for constraint: T extends SomeType
                constraint = self._get_child_by_type(child, 'constraint')
                if constraint:
                    tp_info['constraint'] = self._get_text(constraint).lstrip(' extends ')

                # Check for default: E = Error
                default = self._get_child_by_type(child, 'default_type')
                if default:
                    # Skip the '=' child
                    for dchild in default.children:
                        if dchild.type != '=':
                            tp_info['default'] = self._get_text(dchild)
                            break

                if tp_info.get('name'):
                    result.append(tp_info)

        return result
