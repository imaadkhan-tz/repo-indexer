"""
AST visitor implementation for Java analyzer.

Handles traversal and processing of Java AST nodes using Tree-sitter.
"""

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

from ....core.models import NodeInfo, NodeKind, EdgeType, Issue, Edge
from ..builders import NodeBuilder, EdgeBuilder
from .import_resolver import JavaImportResolver
from ...base import BaseASTVisitor

logger = logging.getLogger(__name__)


class JavaASTVisitor(BaseASTVisitor):
    """
    AST visitor for Java code analysis.

    Walks the Java syntax tree using Tree-sitter and extracts:
    - Package declarations and imports
    - Class, interface, enum, record, and annotation type declarations
    - Method, constructor, and field declarations
    - Method invocations, object creation, and method references
    - Annotations (DECORATED_BY edges)
    - Lambda expressions
    - Inner and anonymous classes
    """

    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        source: str,
        node_builder: NodeBuilder,
        edge_builder: EdgeBuilder,
        imports: JavaImportResolver,
        module_node: NodeInfo,
        issue_detectors: Optional[List] = None,
        detect_issues: bool = False,
    ):
        BaseASTVisitor.__init__(self, file_path, source, repo_root=repo_root)

        self.repo_root = repo_root
        self.node_builder = node_builder
        self.edge_builder = edge_builder
        self.imports = imports
        self.module_node = module_node
        self.detectors = issue_detectors or []
        self.detect_issues = detect_issues
        self.issues: List[Issue] = []

        # Scope tracking for nested classes/methods
        self.scope_stack: List[str] = []
        # Parallel stack of node IDs — avoids symbol table lookup for current scope
        self._scope_node_ids: List[str] = []

        # Counters for synthetic names
        self._anon_counter = 0
        self._lambda_counter = 0

    # --- Core visitor machinery ---

    def visit(self, node: Any) -> None:
        """Visit the AST tree and extract information."""
        self._visit_node(node)

    def _visit_node(self, node: Any):
        """Internal method to visit a node and its children."""
        method_name = f"visit_{node.type}"
        if hasattr(self, method_name):
            getattr(self, method_name)(node)
        else:
            self._visit_children(node)

    def _visit_children(self, node: Any):
        """Visit all children of a node."""
        for child in node.children:
            self._visit_node(child)

    # --- Helper methods ---

    def _get_text(self, node: Any) -> str:
        """Get text content of a node."""
        if not node or node.text is None:
            return ""
        return node.text.decode('utf-8') if isinstance(node.text, bytes) else str(node.text)

    def _get_identifier(self, node: Any) -> str:
        """Extract identifier name from a declaration node."""
        for child in node.children:
            if child.type == 'identifier':
                return self._get_text(child)
        return ""

    def _find_child(self, node: Any, child_type: str) -> Optional[Any]:
        """Find first child of a given type."""
        for child in node.children:
            if child.type == child_type:
                return child
        return None

    def _find_all_children(self, node: Any, child_type: str) -> List[Any]:
        """Find all children of a given type."""
        return [child for child in node.children if child.type == child_type]

    def _find_children_recursive(self, node: Any, child_type: str) -> List[Any]:
        """Find all descendants of a given type (recursive)."""
        results = []
        for child in node.children:
            if child.type == child_type:
                results.append(child)
            results.extend(self._find_children_recursive(child, child_type))
        return results

    def _build_qualified_name(self, name: str) -> str:
        """Build fully qualified name from package + scope stack."""
        parts = [self.imports.package_name] if self.imports.package_name else []
        parts.extend(self.scope_stack)
        parts.append(name)
        return '.'.join(parts)

    def _current_scope_id(self) -> str:
        """Get the node ID of the current scope."""
        if self._scope_node_ids:
            return self._scope_node_ids[-1]
        return self.module_node.id

    @contextmanager
    def _scoped(self, name: str, node_id: str):
        """Context manager for scope push/pop with try/finally safety."""
        self.scope_stack.append(name)
        self._scope_node_ids.append(node_id)
        try:
            yield
        finally:
            self.scope_stack.pop()
            self._scope_node_ids.pop()

    def _get_modifiers(self, node: Any) -> List[str]:
        """Extract modifier keywords from a declaration node."""
        modifiers = []
        for child in node.children:
            if child.type == 'modifiers':
                for mod in child.children:
                    if mod.type in (
                        'public', 'private', 'protected', 'static',
                        'final', 'abstract', 'synchronized', 'native',
                        'transient', 'volatile', 'default', 'sealed',
                        'non-sealed', 'strictfp',
                    ):
                        modifiers.append(mod.type)
        return modifiers

    def _extract_type_parameters(self, node: Any) -> List[str]:
        """Extract generic type parameters: <T, U extends Comparable<U>>."""
        type_params_node = self._find_child(node, 'type_parameters')
        if not type_params_node:
            return []
        params = []
        for param in self._find_all_children(type_params_node, 'type_parameter'):
            params.append(self._get_text(param))
        return params

    def _extract_parameters(self, node: Any) -> List[Dict[str, str]]:
        """Extract method parameters with their types."""
        params = []
        formal_params = self._find_child(node, 'formal_parameters')
        if not formal_params:
            return params

        for param in self._find_all_children(formal_params, 'formal_parameter'):
            param_type = ''
            param_name = ''
            for child in param.children:
                if child.type in ('type_identifier', 'integral_type', 'floating_point_type',
                                  'boolean_type', 'void_type', 'generic_type', 'array_type',
                                  'scoped_type_identifier'):
                    param_type = self._get_text(child)
                elif child.type == 'identifier':
                    param_name = self._get_text(child)
            params.append({'name': param_name or 'unknown', 'type': param_type or 'unknown'})

        # Handle varargs (spread_parameter)
        for param in self._find_all_children(formal_params, 'spread_parameter'):
            param_type = ''
            param_name = ''
            for child in param.children:
                if child.type in ('type_identifier', 'integral_type', 'generic_type', 'array_type'):
                    param_type = self._get_text(child)
                elif child.type == 'identifier':
                    param_name = self._get_text(child)
            params.append({
                'name': param_name or 'unknown',
                'type': (param_type + '...') if param_type else 'unknown...',
            })
        return params

    def _extract_return_type(self, node: Any) -> str:
        """Extract return type from a method declaration."""
        for child in node.children:
            if child.type in ('type_identifier', 'integral_type', 'floating_point_type',
                              'boolean_type', 'void_type', 'generic_type', 'array_type',
                              'scoped_type_identifier'):
                return self._get_text(child)
        return ""

    def _get_base_type_name(self, type_text: str) -> str:
        """Strip generic parameters: CrudRepository<T, Long> -> CrudRepository."""
        depth = 0
        for i, ch in enumerate(type_text):
            if ch == '<':
                if depth == 0:
                    return type_text[:i].strip()
                depth += 1
            elif ch == '>':
                depth -= 1
        return type_text.strip()

    def _extract_javadoc(self, node: Any) -> Optional[str]:
        """Extract Javadoc comment (block_comment starting with /**)."""
        prev = node.prev_named_sibling
        if prev and prev.type == 'block_comment':
            text = self._get_text(prev)
            if text.startswith('/**'):
                return text

        # Also check for comment directly before modifiers
        if node.parent:
            idx = None
            for i, child in enumerate(node.parent.children):
                if child.id == node.id:
                    idx = i
                    break
            if idx is not None and idx > 0:
                prev_child = node.parent.children[idx - 1]
                if prev_child.type == 'block_comment':
                    text = self._get_text(prev_child)
                    if text.startswith('/**'):
                        return text
        return None

    def _get_annotation_name(self, annotation_node: Any) -> str:
        """Extract annotation name from marker_annotation or annotation node."""
        for child in annotation_node.children:
            if child.type == 'identifier':
                return self._get_text(child)
            if child.type == 'scoped_identifier':
                return self._get_text(child)
        return ""

    def _process_annotations(self, node: Any, target_node_info: NodeInfo):
        """Extract annotations from declaration and its modifiers node, create DECORATED_BY edges."""
        nodes_to_check = [node]
        modifiers = self._find_child(node, 'modifiers')
        if modifiers:
            nodes_to_check.append(modifiers)

        for check_node in nodes_to_check:
            for ann_type in ('marker_annotation', 'annotation'):
                for ann_node in self._find_all_children(check_node, ann_type):
                    ann_name = self._get_annotation_name(ann_node)
                    if ann_name:
                        resolved = self.imports.resolve(ann_name)
                        ann_id = self.node_builder.generate_node_id(
                            resolved or ann_name, NodeKind.DECORATOR
                        )
                        self.edge_builder.add_edge(
                            target_node_info.id, ann_id, EdgeType.DECORATED_BY,
                        )

    def _detect_issues(self, tree_sitter_node: Any, entity: NodeInfo):
        """Run issue detectors on node."""
        if not self.detect_issues:
            return

        context = {
            "file": str(self.relative_file_path),
            "span": entity.span,
            "entity_id": entity.id,
            "qname": entity.qname,
            "language": "java",
        }

        for detector in self.detectors:
            supported = detector.get_supported_languages()
            if supported and "java" not in supported:
                continue
            detected_issues = detector.detect(entity, context)
            self.issues.extend(detected_issues)

    def _enrich_method_metadata(self, node: Any, node_info: NodeInfo):
        """Compute metadata needed by issue detectors for methods."""
        # Lines of code
        if node_info.span:
            node_info.metadata['lines_of_code'] = (
                node_info.span.end_line - node_info.span.start_line + 1
            )

        # Cyclomatic complexity
        body = self._find_child(node, 'block') or self._find_child(node, 'constructor_body')
        if body:
            node_info.metadata['cyclomatic_complexity'] = self._calculate_cyclomatic_complexity(body)

        # Export status (public visibility)
        modifiers = node_info.metadata.get('modifiers', [])
        node_info.metadata['is_exported'] = 'public' in modifiers

    def _calculate_cyclomatic_complexity(self, node: Any) -> int:
        """Calculate cyclomatic complexity by counting branching constructs."""
        complexity = 1  # Base complexity
        branching_types = {
            'if_statement', 'for_statement', 'enhanced_for_statement',
            'while_statement', 'do_statement', 'catch_clause',
            'ternary_expression', 'switch_rule',
        }

        def walk(n):
            nonlocal complexity
            if n.type in branching_types:
                complexity += 1
            if n.type == 'switch_block_statement_group':
                complexity += 1
            if n.type == 'binary_expression':
                for child in n.children:
                    if child.type in ('&&', '||'):
                        complexity += 1
            for child in n.children:
                walk(child)

        walk(node)
        return complexity

    def _get_type_name(self, node: Any) -> str:
        """Extract type name from a superclass or type node."""
        for child in node.children:
            if child.type == 'type_identifier':
                return self._get_text(child)
            if child.type == 'generic_type':
                type_id = self._find_child(child, 'type_identifier')
                if type_id:
                    return self._get_text(type_id)
            if child.type == 'scoped_type_identifier':
                return self._get_text(child)
        return self._get_text(node)

    def _get_interface_types(self, interfaces_node: Any) -> List[str]:
        """Extract interface type names from super_interfaces node."""
        result = []
        type_list = self._find_child(interfaces_node, 'type_list')
        target = type_list if type_list else interfaces_node
        for child in target.children:
            if child.type == 'type_identifier':
                result.append(self._get_text(child))
            elif child.type == 'generic_type':
                type_id = self._find_child(child, 'type_identifier')
                if type_id:
                    result.append(self._get_text(type_id))
            elif child.type == 'scoped_type_identifier':
                result.append(self._get_text(child))
        return result

    # --- Visit methods for Java AST node types ---

    def visit_program(self, node: Any):
        """Root node — visit all children."""
        self._visit_children(node)

    def visit_package_declaration(self, node: Any):
        """Handle: package com.example.myapp;"""
        name_node = self._find_child(node, 'scoped_identifier')
        if not name_node:
            name_node = self._find_child(node, 'identifier')
        if name_node:
            package_name = self._get_text(name_node)
            self.imports.set_package(package_name)

    def visit_import_declaration(self, node: Any):
        """
        Handle all import patterns:
        - import com.example.Foo;
        - import com.example.*;
        - import static com.example.Foo.bar;
        - import static com.example.Foo.*;
        """
        is_static = any(c.type == 'static' for c in node.children)

        # Get the import path
        path_node = self._find_child(node, 'scoped_identifier')
        if not path_node:
            path_node = self._find_child(node, 'identifier')
        if not path_node:
            return

        import_path = self._get_text(path_node)

        # Check for wildcard import
        asterisk = self._find_child(node, 'asterisk')
        is_wildcard = asterisk is not None

        if is_wildcard:
            self.imports.add_wildcard_import(import_path, is_static=is_static)
        else:
            self.imports.add_single_import(import_path, is_static=is_static)

        # Create IMPORTS edge from module to imported entity
        target_node = self.node_builder.external_node(
            f"{import_path}.*" if is_wildcard else import_path
        )
        self.edge_builder.add_edge(
            self.module_node.id,
            target_node.id,
            EdgeType.IMPORTS,
            is_static=is_static,
            is_wildcard=is_wildcard,
        )

    def visit_class_declaration(self, node: Any):
        """Handle class declarations including abstract, sealed, final."""
        name = self._get_identifier(node)
        if not name:
            return

        qname = self._build_qualified_name(name)
        modifiers = self._get_modifiers(node)
        type_params = self._extract_type_parameters(node)
        docstring = self._extract_javadoc(node)

        class_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.CLASS,
                qname=qname,
                name=name,
                node=node,
                modifiers=modifiers,
                is_abstract='abstract' in modifiers,
                is_final='final' in modifiers,
                is_sealed='sealed' in modifiers,
                is_static='static' in modifiers,
                type_parameters=type_params,
                docstring=docstring or "",
                has_documentation=bool(docstring),
            )
        )

        # MEMBER_OF edge to parent scope
        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(class_node.id, parent_id, EdgeType.MEMBER_OF)

        # INHERITS edge for superclass
        superclass_node = self._find_child(node, 'superclass')
        if superclass_node:
            superclass_name = self._get_base_type_name(self._get_type_name(superclass_node))
            resolved = self.imports.resolve(superclass_name)
            target = self.node_builder.external_node(resolved or superclass_name)
            self.edge_builder.add_edge(class_node.id, target.id, EdgeType.INHERITS)

        # IMPLEMENTS edges for interfaces
        interfaces_node = self._find_child(node, 'super_interfaces')
        if interfaces_node:
            for iface in self._get_interface_types(interfaces_node):
                iface_base = self._get_base_type_name(iface)
                resolved = self.imports.resolve(iface_base)
                target = self.node_builder.external_node(resolved or iface_base)
                self.edge_builder.add_edge(class_node.id, target.id, EdgeType.IMPLEMENTS)

        # Annotations
        self._process_annotations(node, class_node)

        # Content
        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            class_node.id, class_node.kind, class_node.qname, class_node.file,
            code=code, docstring=docstring or ""
        )

        # Issue detection
        self._detect_issues(node, class_node)

        # Visit body
        with self._scoped(name, class_node.id):
            body = self._find_child(node, 'class_body')
            if body:
                self._visit_children(body)

    def visit_interface_declaration(self, node: Any):
        """Handle interface declarations including default methods."""
        name = self._get_identifier(node)
        if not name:
            return

        qname = self._build_qualified_name(name)
        modifiers = self._get_modifiers(node)
        type_params = self._extract_type_parameters(node)
        docstring = self._extract_javadoc(node)

        iface_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.INTERFACE,
                qname=qname,
                name=name,
                node=node,
                modifiers=modifiers,
                type_parameters=type_params,
                is_sealed='sealed' in modifiers,
                docstring=docstring or "",
                has_documentation=bool(docstring),
            )
        )

        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(iface_node.id, parent_id, EdgeType.MEMBER_OF)

        # INHERITS edges for extended interfaces
        extends_node = self._find_child(node, 'extends_interfaces')
        if extends_node:
            for iface in self._get_interface_types(extends_node):
                iface_base = self._get_base_type_name(iface)
                resolved = self.imports.resolve(iface_base)
                target = self.node_builder.external_node(resolved or iface_base)
                self.edge_builder.add_edge(iface_node.id, target.id, EdgeType.INHERITS)

        self._process_annotations(node, iface_node)

        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            iface_node.id, iface_node.kind, iface_node.qname, iface_node.file,
            code=code, docstring=docstring or ""
        )

        self._detect_issues(node, iface_node)

        with self._scoped(name, iface_node.id):
            body = self._find_child(node, 'interface_body')
            if body:
                self._visit_children(body)

    def visit_enum_declaration(self, node: Any):
        """Handle enum declarations with constants and methods."""
        name = self._get_identifier(node)
        if not name:
            return

        qname = self._build_qualified_name(name)
        modifiers = self._get_modifiers(node)
        docstring = self._extract_javadoc(node)

        enum_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.ENUM,
                qname=qname,
                name=name,
                node=node,
                modifiers=modifiers,
                docstring=docstring or "",
                has_documentation=bool(docstring),
            )
        )

        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(enum_node.id, parent_id, EdgeType.MEMBER_OF)

        # IMPLEMENTS edges for interfaces
        interfaces_node = self._find_child(node, 'super_interfaces')
        if interfaces_node:
            for iface in self._get_interface_types(interfaces_node):
                iface_base = self._get_base_type_name(iface)
                resolved = self.imports.resolve(iface_base)
                target = self.node_builder.external_node(resolved or iface_base)
                self.edge_builder.add_edge(enum_node.id, target.id, EdgeType.IMPLEMENTS)

        self._process_annotations(node, enum_node)

        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            enum_node.id, enum_node.kind, enum_node.qname, enum_node.file,
            code=code, docstring=docstring or ""
        )

        # Visit enum body (enum constants are handled via visit_enum_constant dispatch)
        with self._scoped(name, enum_node.id):
            body = self._find_child(node, 'enum_body')
            if body:
                self._visit_children(body)

    def visit_enum_constant(self, node: Any):
        """Handle individual enum constants (dispatched from _visit_node)."""
        name = self._get_identifier(node)
        if not name:
            return

        # Build qname using scope stack (enum is already on the stack)
        qname = self._build_qualified_name(name)
        constant_info = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.CONSTANT,
                qname=qname,
                name=name,
                node=node,
            )
        )
        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(constant_info.id, parent_id, EdgeType.MEMBER_OF)

        # Visit arguments and anonymous class body within the enum constant
        class_body = self._find_child(node, 'class_body')
        if class_body:
            with self._scoped(name, constant_info.id):
                self._visit_children(class_body)
        else:
            # Visit argument list for method invocations inside enum constant args
            args = self._find_child(node, 'argument_list')
            if args:
                self._visit_children(args)

    def visit_record_declaration(self, node: Any):
        """Handle Java record declarations (Java 14+)."""
        name = self._get_identifier(node)
        if not name:
            return

        qname = self._build_qualified_name(name)
        modifiers = self._get_modifiers(node)
        type_params = self._extract_type_parameters(node)
        docstring = self._extract_javadoc(node)

        record_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.CLASS,
                qname=qname,
                name=name,
                node=node,
                modifiers=modifiers,
                is_record=True,
                type_parameters=type_params,
                docstring=docstring or "",
                has_documentation=bool(docstring),
            )
        )

        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(record_node.id, parent_id, EdgeType.MEMBER_OF)

        # IMPLEMENTS edges
        interfaces_node = self._find_child(node, 'super_interfaces')
        if interfaces_node:
            for iface in self._get_interface_types(interfaces_node):
                iface_base = self._get_base_type_name(iface)
                resolved = self.imports.resolve(iface_base)
                target = self.node_builder.external_node(resolved or iface_base)
                self.edge_builder.add_edge(record_node.id, target.id, EdgeType.IMPLEMENTS)

        self._process_annotations(node, record_node)

        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            record_node.id, record_node.kind, record_node.qname, record_node.file,
            code=code, docstring=docstring or ""
        )

        # Extract record components as PROPERTY nodes (item 35)
        self._extract_record_components(node, record_node)

        with self._scoped(name, record_node.id):
            body = self._find_child(node, 'class_body') or self._find_child(node, 'record_body')
            if body:
                self._visit_children(body)

    def _extract_record_components(self, node: Any, record_node: NodeInfo):
        """Extract record components (parameters in record header) as PROPERTY nodes."""
        formal_params = self._find_child(node, 'formal_parameters')
        if not formal_params:
            return

        for param in self._find_all_children(formal_params, 'formal_parameter'):
            param_type = ''
            param_name = ''
            for child in param.children:
                if child.type in ('type_identifier', 'integral_type', 'floating_point_type',
                                  'boolean_type', 'generic_type', 'array_type',
                                  'scoped_type_identifier'):
                    param_type = self._get_text(child)
                elif child.type == 'identifier':
                    param_name = self._get_text(child)

            if not param_name:
                continue

            qname = self._build_qualified_name(param_name)
            component_node = self.node_builder.ensure_node(
                self.node_builder.mk_node(
                    kind=NodeKind.PROPERTY,
                    qname=qname,
                    name=param_name,
                    node=param,
                    type=param_type,
                    is_record_component=True,
                    is_final=True,
                )
            )
            self.edge_builder.add_edge(component_node.id, record_node.id, EdgeType.MEMBER_OF)

    def visit_annotation_type_declaration(self, node: Any):
        """Handle annotation type declarations: @interface MyAnnotation { ... }"""
        name = self._get_identifier(node)
        if not name:
            return

        qname = self._build_qualified_name(name)
        modifiers = self._get_modifiers(node)
        docstring = self._extract_javadoc(node)

        ann_type_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.CLASS,
                qname=qname,
                name=name,
                node=node,
                modifiers=modifiers,
                is_annotation_type=True,
                docstring=docstring or "",
                has_documentation=bool(docstring),
            )
        )

        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(ann_type_node.id, parent_id, EdgeType.MEMBER_OF)

        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            ann_type_node.id, ann_type_node.kind, ann_type_node.qname, ann_type_node.file,
            code=code, docstring=docstring or ""
        )

        with self._scoped(name, ann_type_node.id):
            body = self._find_child(node, 'annotation_type_body')
            if body:
                self._visit_children(body)

    def _build_method_qname(self, name: str, parameters: list) -> str:
        """Build qualified name for a method, including parameter types for overload disambiguation."""
        base_qname = self._build_qualified_name(name)
        if parameters:
            param_types = ','.join(p.get('type', 'unknown') for p in parameters)
            return f"{base_qname}({param_types})"
        return f"{base_qname}()"

    def visit_method_declaration(self, node: Any):
        """Handle method declarations."""
        name = self._get_identifier(node)
        if not name:
            return

        modifiers = self._get_modifiers(node)
        type_params = self._extract_type_parameters(node)
        docstring = self._extract_javadoc(node)
        parameters = self._extract_parameters(node)
        return_type = self._extract_return_type(node)

        qname = self._build_method_qname(name, parameters)

        method_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.METHOD,
                qname=qname,
                name=name,
                node=node,
                modifiers=modifiers,
                is_abstract='abstract' in modifiers,
                is_static='static' in modifiers,
                is_final='final' in modifiers,
                is_synchronized='synchronized' in modifiers,
                is_default='default' in modifiers,
                type_parameters=type_params,
                parameter_count=len(parameters),
                parameters=parameters,
                return_type=return_type,
                docstring=docstring or "",
                has_documentation=bool(docstring),
            )
        )

        # MEMBER_OF edge to parent class/interface
        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(method_node.id, parent_id, EdgeType.MEMBER_OF)

        self._process_annotations(node, method_node)

        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            method_node.id, method_node.kind, method_node.qname, method_node.file,
            code=code, docstring=docstring or ""
        )

        # Enrich metadata and detect issues
        if self.detect_issues:
            self._enrich_method_metadata(node, method_node)
            self._detect_issues(node, method_node)

        # Visit method body
        with self._scoped(name, method_node.id):
            body = self._find_child(node, 'block')
            if body:
                self._visit_children(body)

    def visit_constructor_declaration(self, node: Any):
        """Handle constructor declarations."""
        name = self._get_identifier(node)
        if not name:
            return

        # The class name is already on the scope stack, so we only need to append <init>.
        # Using just "<init>" produces package.ClassName.<init> correctly.
        ctor_qname = self._build_qualified_name("<init>")
        modifiers = self._get_modifiers(node)
        docstring = self._extract_javadoc(node)
        parameters = self._extract_parameters(node)

        ctor_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.METHOD,
                qname=ctor_qname,
                name=name,
                node=node,
                modifiers=modifiers,
                is_constructor=True,
                parameter_count=len(parameters),
                parameters=parameters,
                docstring=docstring or "",
                has_documentation=bool(docstring),
            )
        )

        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(ctor_node.id, parent_id, EdgeType.MEMBER_OF)

        self._process_annotations(node, ctor_node)

        code = self.node_builder.slice_text(node)
        self.edge_builder.add_content(
            ctor_node.id, ctor_node.kind, ctor_node.qname, ctor_node.file,
            code=code, docstring=docstring or ""
        )

        if self.detect_issues:
            self._enrich_method_metadata(node, ctor_node)
            self._detect_issues(node, ctor_node)

        # Use <init> as scope name to avoid duplicating class name on scope stack
        with self._scoped('<init>', ctor_node.id):
            body = self._find_child(node, 'constructor_body')
            if body:
                self._visit_children(body)

    def visit_field_declaration(self, node: Any):
        """Handle field declarations (instance and static variables)."""
        modifiers = self._get_modifiers(node)

        # Extract field type
        type_name = ""
        for child in node.children:
            if child.type in ('type_identifier', 'integral_type', 'floating_point_type',
                              'boolean_type', 'void_type', 'generic_type', 'array_type',
                              'scoped_type_identifier'):
                type_name = self._get_text(child)
                break

        # A field_declaration can declare multiple variables
        declarators = self._find_all_children(node, 'variable_declarator')
        single_declarator = len(declarators) == 1

        for declarator in declarators:
            name = self._get_identifier(declarator)
            if not name:
                continue

            qname = self._build_qualified_name(name)

            # static final -> CONSTANT, otherwise PROPERTY
            is_constant = 'static' in modifiers and 'final' in modifiers
            kind = NodeKind.CONSTANT if is_constant else NodeKind.PROPERTY

            # Use the declarator node for span when there are multiple declarators
            # so each variable gets its own distinct span and content.
            span_node = node if single_declarator else declarator

            field_node = self.node_builder.ensure_node(
                self.node_builder.mk_node(
                    kind=kind,
                    qname=qname,
                    name=name,
                    node=span_node,
                    modifiers=modifiers,
                    type=type_name,
                    is_static='static' in modifiers,
                    is_final='final' in modifiers,
                )
            )

            parent_id = self._current_scope_id()
            self.edge_builder.add_edge(field_node.id, parent_id, EdgeType.MEMBER_OF)

            # Add content node for field (enables vector search)
            code = self.node_builder.slice_text(span_node)
            self.edge_builder.add_content(
                field_node.id, field_node.kind, field_node.qname, field_node.file,
                code=code, docstring=""
            )

    def visit_static_initializer(self, node: Any):
        """Handle static initializer blocks: static { ... }."""
        # Use the enclosing class as the scope (via _current_scope_id)
        # so CALLS edges from within the block are attributed to the class.
        parent_id = self._current_scope_id()
        block = self._find_child(node, 'block')
        if block:
            # Push a synthetic scope with the parent class's node ID
            # so calls inside are correctly attributed
            with self._scoped('<clinit>', parent_id):
                self._visit_children(block)

    def visit_method_invocation(self, node: Any):
        """Handle method calls: obj.method(args) or method(args)."""
        # Extract the method name — last identifier before argument_list
        name_node = node.child_by_field_name('name')
        if not name_node:
            # Fallback: find identifier children
            identifiers = self._find_all_children(node, 'identifier')
            name_node = identifiers[-1] if identifiers else None

        if not name_node:
            self._visit_children(node)
            return

        method_name = self._get_text(name_node)
        caller_id = self._current_scope_id()

        if caller_id and caller_id != self.module_node.id:
            # Try to resolve the target object for qualified calls
            object_node = node.child_by_field_name('object')
            is_chain_call = False
            if object_node:
                # Detect chained calls: obj is itself a method_invocation
                if object_node.type == 'method_invocation':
                    is_chain_call = True

                obj_text = self._get_text(object_node)
                # Try to resolve the object type and build qualified target
                resolved = self.imports.resolve(obj_text)
                if resolved:
                    target_qname = f"{resolved}.{method_name}"
                else:
                    target_qname = f"{obj_text}.{method_name}"
            else:
                # Unqualified call — could be same-class method
                target_qname = method_name

            target_id = self.node_builder.generate_node_id(target_qname, NodeKind.EXTERNAL)
            edge_props = {}
            if is_chain_call:
                edge_props['confidence'] = 'low'
            self.edge_builder.add_edge(caller_id, target_id, EdgeType.CALLS, **edge_props)

        self._visit_children(node)

    def visit_object_creation_expression(self, node: Any):
        """Handle: new ClassName(args) and anonymous classes."""
        type_node = self._find_child(node, 'type_identifier')
        if not type_node:
            # Could be a generic type: new ArrayList<String>()
            generic_type = self._find_child(node, 'generic_type')
            if generic_type:
                type_node = self._find_child(generic_type, 'type_identifier')

        if not type_node:
            # Could be scoped: new com.example.Foo()
            type_node = self._find_child(node, 'scoped_type_identifier')

        if type_node:
            class_name = self._get_base_type_name(self._get_text(type_node))
            resolved = self.imports.resolve(class_name)
            target = self.node_builder.external_node(resolved or class_name)

            caller_id = self._current_scope_id()
            if caller_id and caller_id != self.module_node.id:
                self.edge_builder.add_edge(caller_id, target.id, EdgeType.INSTANTIATES)

        # Check for anonymous class body
        class_body = self._find_child(node, 'class_body')
        if class_body:
            anon_name = f"Anonymous${self._anon_counter}"
            self._anon_counter += 1
            qname = self._build_qualified_name(anon_name)

            anon_node = self.node_builder.ensure_node(
                self.node_builder.mk_node(
                    kind=NodeKind.CLASS,
                    qname=qname,
                    name=anon_name,
                    node=node,
                    is_anonymous=True,
                )
            )

            parent_id = self._current_scope_id()
            self.edge_builder.add_edge(anon_node.id, parent_id, EdgeType.MEMBER_OF)

            with self._scoped(anon_name, anon_node.id):
                self._visit_children(class_body)
        else:
            self._visit_children(node)

    def visit_method_reference(self, node: Any):
        """
        Handle method references: Foo::bar, this::method, String::valueOf, Foo::new.
        Creates a CALLS edge (or INSTANTIATES for constructor references).
        """
        # Children: object :: method_name_or_new
        object_node = None
        method_name_node = None
        is_constructor_ref = False

        for child in node.children:
            if child.type == '::':
                continue
            elif child.type == 'new':
                method_name_node = child
                is_constructor_ref = True
            elif child.type == 'identifier' and object_node is not None:
                method_name_node = child
            elif child.type in ('identifier', 'type_identifier', 'scoped_type_identifier'):
                object_node = child
            elif child.type in ('this', 'super'):
                object_node = child
            elif child.type == 'field_access':
                object_node = child

        caller_id = self._current_scope_id()
        if not caller_id or caller_id == self.module_node.id:
            return

        if is_constructor_ref and object_node:
            # Foo::new -> INSTANTIATES edge
            obj_name = self._get_text(object_node)
            resolved = self.imports.resolve(obj_name)
            target = self.node_builder.external_node(resolved or obj_name)
            self.edge_builder.add_edge(caller_id, target.id, EdgeType.INSTANTIATES)
        elif method_name_node:
            method_name = self._get_text(method_name_node)
            if object_node:
                obj_name = self._get_text(object_node)
                resolved = self.imports.resolve(obj_name)
                if resolved:
                    target_qname = f"{resolved}.{method_name}"
                else:
                    target_qname = f"{obj_name}.{method_name}"
            else:
                target_qname = method_name

            target_id = self.node_builder.generate_node_id(target_qname, NodeKind.EXTERNAL)
            self.edge_builder.add_edge(caller_id, target_id, EdgeType.CALLS)

    def visit_lambda_expression(self, node: Any):
        """Handle Java lambda expressions: (args) -> { body }."""
        lambda_name = f"lambda${self._lambda_counter}"
        self._lambda_counter += 1
        qname = self._build_qualified_name(lambda_name)

        lambda_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(
                kind=NodeKind.FUNCTION,
                qname=qname,
                name=lambda_name,
                node=node,
                is_lambda=True,
            )
        )

        parent_id = self._current_scope_id()
        self.edge_builder.add_edge(lambda_node.id, parent_id, EdgeType.MEMBER_OF)

        # Visit lambda body
        with self._scoped(lambda_name, lambda_node.id):
            body = self._find_child(node, 'block')
            if body:
                self._visit_children(body)
            else:
                # Expression lambda: (x) -> x + 1
                self._visit_children(node)

    # --- Result ---

    def get_results(self) -> Tuple[Dict[str, NodeInfo], List[Edge], List[Issue]]:
        """Get the results of the AST traversal."""
        return (
            self.node_builder.nodes,
            self.edge_builder.edges,
            self.issues,
        )
