"""
AST visitor implementation for Python analyzer.

Handles traversal and processing of Python AST nodes.
"""

import ast
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union, Any

from ....core.models import NodeInfo, NodeKind, EdgeType, Issue, Edge
from ..builders import NodeBuilder, EdgeBuilder
from .import_resolver import PythonImportResolver
from ...base import BaseASTVisitor


logger = logging.getLogger(__name__)


class PythonASTVisitor(BaseASTVisitor, ast.NodeVisitor):
    """
    AST visitor for Python code analysis.
    
    This class walks the Python AST and extracts:
    - Module, class, function, and variable definitions
    - Import statements and dependencies
    - Function calls and instantiations
    - Type annotations
    - Documentation strings
    """
    
    def __init__(
        self,
        repo_root: Path,
        file_path: Path,
        source: str,
        module_qname: str,
        node_builder: NodeBuilder,
        edge_builder: EdgeBuilder,
        imports: PythonImportResolver,
        module_node: NodeInfo,
        detect_issues: bool = False,
        issue_detectors: Optional[List] = None
    ):
        """
        Initialize the AST visitor.
        
        Args:
            repo_root: Repository root directory
            file_path: Path to the file being analyzed
            source: Source code content
            module_qname: Fully qualified module name
            node_builder: Node builder instance
            edge_builder: Edge builder instance
            imports: Import resolver
            module_node: The module node info
            detect_issues: Whether to run issue detection
            issue_detectors: Optional list of issue detector instances
        """
        # Initialize BaseASTVisitor with repo_root for relative path computation
        BaseASTVisitor.__init__(self, file_path, source, repo_root=repo_root)

        self.repo_root = repo_root
        self.module_qname = module_qname
        self.node_builder = node_builder
        self.edge_builder = edge_builder
        self.imports = imports
        self.module_node = module_node
        
        self.scope_stack: List[str] = [module_qname]
        self.detect_issues = detect_issues
        self.detectors = issue_detectors or []
        self.issues: List[Issue] = []
        
        # Imported entities cache: maps local name -> (resolved qname, node kind)
        self.imported_entities: Dict[str, Optional[Tuple[str, NodeKind]]] = {}
    
    # Helper methods
    def _expr_to_qname(self, expr: ast.AST) -> Optional[str]:
        """Convert expression to qualified name."""
        if isinstance(expr, ast.Name):
            # Use resolve_with_global_context for better cross-file resolution
            result = self.imports.resolve_with_global_context(expr.id)
            if result:
                # Return the actual qname from global symbol table if found
                return result[0]
            # Fallback to local resolution
            resolved = self.imports.resolve(expr.id)
            if resolved:
                return resolved
            return f"{self.module_qname}.{expr.id}"

        if isinstance(expr, ast.Attribute):
            base = self._expr_to_qname(expr.value)
            if base:
                return f"{base}.{expr.attr}"

        if isinstance(expr, ast.Call):
            return self._expr_to_qname(expr.func)

        if isinstance(expr, ast.Subscript):
            return self._expr_to_qname(expr.value)

        return None
    
    def _extract_names(self, node: ast.AST) -> List[str]:
        """Extract variable names from assignment target."""
        names: List[str] = []
        if isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for el in node.elts:
                names.extend(self._extract_names(el))
        return names
    
    def _is_class_reference(self, qname: str) -> bool:
        """Check if a qualified name refers to a class."""
        # Check symbol table first
        if qname in self.node_builder.symbol_table:
            return self.node_builder.symbol_table[qname].kind == NodeKind.CLASS
        
        # Check if it's an imported internal entity
        parts = qname.split('.')
        base_name = parts[-1]
        resolved = self._resolve_imported_entity(base_name)
        if resolved:
            _, kind = resolved
            return kind == NodeKind.CLASS
        
        # Common class naming patterns (CamelCase starting with uppercase)
        if base_name and base_name[0].isupper() and not base_name.isupper():
            return True
        
        # Known exception classes and common types
        known_classes = {
            'Exception', 'BaseException', 'ValueError', 'TypeError', 'KeyError',
            'AttributeError', 'IndexError', 'RuntimeError', 'NotImplementedError',
            'dict', 'list', 'set', 'tuple', 'frozenset', 'str', 'int', 'float',
            'bool', 'bytes', 'bytearray', 'object', 'type', 'property',
        }
        
        return base_name in known_classes
    
    def _resolve_imported_entity(self, name: str) -> Optional[Tuple[str, NodeKind]]:
        """Resolve an imported name to its fully qualified name and kind if it's from an internal module."""
        # Check cache first
        if name in self.imported_entities:
            return self.imported_entities.get(name)
        
        # Try to resolve through imports with global context
        result = self.imports.resolve_with_global_context(name)
        if result:
            resolved_qname, node_info = result
            if node_info:
                # Found in global symbol table - use its kind
                kind = node_info.kind
                self.imported_entities[name] = (resolved_qname, kind)
                logger.debug(
                    f"Resolved '{name}' to internal {kind.value} '{resolved_qname}' "
                    f"from global symbol table via resolve_with_global_context"
                )
                return (resolved_qname, kind)
            # Has qname but not in symbol table yet - continue with file checks
            resolved_qname_from_context = resolved_qname
        else:
            # Fallback to basic resolution
            resolved_qname_from_context = self.imports.resolve(name)
        
        resolved_qname = resolved_qname_from_context
        if not resolved_qname:
            self.imported_entities[name] = None
            return None
        
        # Known external packages/standard library
        external_prefixes = {
            'typing', 'collections', 'abc', 'os', 'sys', 'pathlib', 're',
            'datetime', 'json', 'logging', 'asyncio', 'functools', 'itertools',
            'pydantic', 'fastapi', 'sqlalchemy', 'sqlmodel', 'starlette',
            'uvicorn', 'requests', 'httpx', 'aiohttp', 'pytest', 'unittest',
            'numpy', 'pandas', 'scipy', 'sklearn', 'torch', 'tensorflow',
            'django', 'flask', 'boto3', 'redis', 'celery', 'gunicorn',
            'alembic', 'psycopg2', 'pymongo', 'elasticsearch', 'kafka',
        }
        
        # Check if it starts with a known external package
        first_part = resolved_qname.split('.')[0]
        
        # Skip leading dots from relative imports
        if first_part == '':
            resolved_qname = resolved_qname.lstrip('.')
            first_part = resolved_qname.split('.')[0] if resolved_qname else ''
        
        if first_part in external_prefixes:
            self.imported_entities[name] = None
            return None
        
        # Check if this corresponds to an actual file in the repository
        parts = resolved_qname.split('.')
        
        for split_idx in range(len(parts), 0, -1):
            module_parts = parts[:split_idx]
            module_path = '/'.join(module_parts)
            
            # Try different potential file locations
            potential_paths = [
                self.repo_root / f"{module_path}.py",
                self.repo_root / f"{module_path}.pyx",
                self.repo_root / f"{module_path}.pyi",
                self.repo_root / module_path / "__init__.py",
            ]
            
            # Check if any of these paths exist in the repository
            for potential_path in potential_paths:
                if potential_path.exists() and potential_path.is_relative_to(self.repo_root):
                    entity_name = parts[-1]
                    
                    # Check global symbol table first for the actual kind
                    if self.node_builder.global_symbol_table:
                        existing = self.node_builder.global_symbol_table.get(resolved_qname)
                        if existing:
                            # Use the actual kind from the definition
                            kind = existing.kind
                            self.imported_entities[name] = (resolved_qname, kind)
                            logger.debug(
                                f"Resolved '{name}' to internal {kind.value} '{resolved_qname}' "
                                f"from global symbol table"
                            )
                            return (resolved_qname, kind)
                    
                    # Fallback to heuristic if not in symbol table yet
                    # Heuristic: CamelCase starting with uppercase -> likely CLASS
                    if entity_name and entity_name[0].isupper() and not entity_name.isupper():
                        kind = NodeKind.CLASS
                    else:
                        # Default to FUNCTION (most common for lowercase names)
                        # Note: Could be VARIABLE, but we can't determine without AST analysis
                        kind = NodeKind.FUNCTION
                    
                    self.imported_entities[name] = (resolved_qname, kind)
                    logger.debug(
                        f"Resolved '{name}' to internal {kind.value} '{resolved_qname}' "
                        f"(found at {potential_path.relative_to(self.repo_root)})"
                    )
                    return (resolved_qname, kind)
        
        # External import
        self.imported_entities[name] = None
        return None
    
    def _find_enclosing_callable(self, node: ast.AST) -> Optional[NodeInfo]:
        """Find the function/method containing this node."""
        lineno = getattr(node, "lineno", 0)
        if not lineno:
            return None

        candidates = [
            n for n in self.node_builder.nodes.values()
            if n.kind in {NodeKind.FUNCTION, NodeKind.METHOD}
            and n.span
            and n.span.start_line <= lineno <= n.span.end_line
        ]

        if not candidates:
            return None

        # Return the smallest enclosing function
        candidates.sort(key=lambda n: (n.span.end_line - n.span.start_line) if n.span else 10**9)
        return candidates[0]
    
    def _detect_issues(self, node: ast.AST, entity: NodeInfo):
        """Run issue detectors on node."""
        if not self.detect_issues:
            return

        context = {
            "file": str(self.relative_file_path),
            "span": entity.span,
            "entity_id": entity.id,
            "qname": entity.qname,
            "language": "python",
        }

        for detector in self.detectors:
            # Check if detector supports this language
            supported = detector.get_supported_languages()
            if supported and "python" not in supported:
                continue

            issues = detector.detect(node, context)
            self.issues.extend(issues)
    
    # AST visitor methods
    def visit_Import(self, node: ast.Import):
        """Handle import statements."""
        for alias in node.names:
            self.imports.add_import(alias.name, alias.asname)
            target_node = self.node_builder.external_node(alias.name)
            self.edge_builder.add_edge(
                self.module_node.id,
                target_node.id,
                EdgeType.IMPORTS,
                alias=alias.asname or alias.name
            )
        self.generic_visit(node)
    
    def visit_ImportFrom(self, node: ast.ImportFrom):
        """Handle from...import statements."""
        module = node.module or ""
        names = [(alias.name, alias.asname) for alias in node.names]
        level = node.level or 0

        self.imports.add_from_import(module or None, names, level)

        target_mod = ("." * level + module).rstrip(".")
        if target_mod:
            target_node = self.node_builder.external_node(target_mod)
            self.edge_builder.add_edge(self.module_node.id, target_node.id, EdgeType.IMPORTS)
        elif level > 0:
            # Bare relative import: "from . import X", "from .. import Y"
            # No module name, so create an IMPORTS edge per imported name
            # to ensure the dependency graph captures these relationships.
            for name, _ in names:
                resolved = self.imports.resolve(name)
                edge_target = resolved or ("." * level + name)
                target_node = self.node_builder.external_node(edge_target)
                self.edge_builder.add_edge(self.module_node.id, target_node.id, EdgeType.IMPORTS)

        self.generic_visit(node)
    
    def visit_ClassDef(self, node: ast.ClassDef):
        """Handle class definitions."""
        qname = f"{self.scope_stack[-1]}.{node.name}"
        class_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(NodeKind.CLASS, qname, node.name, node)
        )

        self.edge_builder.add_edge(self.module_node.id, class_node.id, EdgeType.DECLARES)
        self.edge_builder.add_edge(class_node.id, self.module_node.id, EdgeType.DEFINES)

        # Base classes
        for base in node.bases:
            base_qname = self._expr_to_qname(base)
            if base_qname:
                base_node = self.node_builder.external_node(base_qname)
                if any(pattern in base_qname for pattern in ['Protocol', 'ABC', 'Interface']):
                    self.edge_builder.add_edge(class_node.id, base_node.id, EdgeType.IMPLEMENTS)
                else:
                    self.edge_builder.add_edge(class_node.id, base_node.id, EdgeType.INHERITS)

        # Keyword-only bases
        for keyword in node.keywords:
            if keyword.arg in ('metaclass',):
                keyword_qname = self._expr_to_qname(keyword.value)
                if keyword_qname:
                    keyword_node = self.node_builder.external_node(keyword_qname)
                    self.edge_builder.add_edge(class_node.id, keyword_node.id, EdgeType.EXTENDS)

        # Decorators
        for dec in node.decorator_list:
            dec_qname = self._expr_to_qname(dec)
            if dec_qname:
                dec_node = self.node_builder.external_node(dec_qname)
                self.edge_builder.add_edge(class_node.id, dec_node.id, EdgeType.DECORATED_BY)

        # Content and issues
        docstring = ast.get_docstring(node)
        self.edge_builder.add_content(
            class_node.id,
            class_node.kind,
            class_node.qname,
            class_node.file,
            code=self.node_builder.slice_text(node),
            docstring=docstring or ""
        )
        self._detect_issues(node, class_node)

        # Enter class scope
        self.scope_stack.append(qname)
        self.generic_visit(node)
        self.scope_stack.pop()
    
    def visit_FunctionDef(self, node: ast.FunctionDef):
        """Handle function definitions."""
        self._handle_function(node)
    
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        """Handle async function definitions."""
        self._handle_function(node)
    
    def _handle_function(self, node: Union[ast.FunctionDef, ast.AsyncFunctionDef]):
        """Handle function/method definition."""
        in_class = len(self.scope_stack) > 1 and "." in self.scope_stack[-1]
        qname = f"{self.scope_stack[-1]}.{node.name}"
        kind = NodeKind.METHOD if in_class else NodeKind.FUNCTION

        func_node = self.node_builder.ensure_node(
            self.node_builder.mk_node(kind, qname, node.name, node)
        )

        if in_class:
            class_qname = self.scope_stack[-1]
            class_node = next(
                (n for n in self.node_builder.nodes.values() 
                 if n.qname == class_qname and n.kind == NodeKind.CLASS),
                None
            )
            target = class_node or self.node_builder.external_node(class_qname)
            self.edge_builder.add_edge(func_node.id, target.id, EdgeType.MEMBER_OF)
        else:
            self.edge_builder.add_edge(self.module_node.id, func_node.id, EdgeType.DECLARES)
            self.edge_builder.add_edge(func_node.id, self.module_node.id, EdgeType.DEFINES)

        # Decorators
        for dec in node.decorator_list:
            dec_qname = self._expr_to_qname(dec)
            if dec_qname:
                dec_node = self.node_builder.external_node(dec_qname)
                self.edge_builder.add_edge(func_node.id, dec_node.id, EdgeType.DECORATED_BY)

        # Return type annotation
        if node.returns:
            return_type_qname = self._expr_to_qname(node.returns)
            if return_type_qname:
                return_type_node = self.node_builder.external_node(return_type_qname)
                self.edge_builder.add_edge(
                    func_node.id,
                    return_type_node.id,
                    EdgeType.RETURNS,
                    annotation_type='return'
                )

        # Parameter type annotations and parameters
        for arg in node.args.args + node.args.posonlyargs + node.args.kwonlyargs:
            if arg.annotation:
                arg_type_qname = self._expr_to_qname(arg.annotation)
                if arg_type_qname:
                    arg_type_node = self.node_builder.external_node(arg_type_qname)
                    self.edge_builder.add_edge(
                        func_node.id,
                        arg_type_node.id,
                        EdgeType.ANNOTATED_WITH,
                        parameter=arg.arg,
                        annotation_type='parameter'
                    )
            
            # Create PARAMETER edge
            param_qname = f"{qname}.{arg.arg}"
            param_node = self.node_builder.mk_node(
                NodeKind.VARIABLE,
                qname=param_qname,
                name=arg.arg,
                node=arg,
            )
            param_node_info = self.node_builder.ensure_node(param_node)
            self.edge_builder.add_edge(
                func_node.id,
                param_node_info.id,
                EdgeType.PARAMETER,
                parameter=arg.arg,
                has_default=False
            )

        # Vararg and kwarg annotations
        if node.args.vararg and node.args.vararg.annotation:
            vararg_type_qname = self._expr_to_qname(node.args.vararg.annotation)
            if vararg_type_qname:
                vararg_type_node = self.node_builder.external_node(vararg_type_qname)
                self.edge_builder.add_edge(
                    func_node.id,
                    vararg_type_node.id,
                    EdgeType.ANNOTATED_WITH,
                    parameter=f"*{node.args.vararg.arg}",
                    annotation_type='vararg'
                )

        if node.args.kwarg and node.args.kwarg.annotation:
            kwarg_type_qname = self._expr_to_qname(node.args.kwarg.annotation)
            if kwarg_type_qname:
                kwarg_type_node = self.node_builder.external_node(kwarg_type_qname)
                self.edge_builder.add_edge(
                    func_node.id,
                    kwarg_type_node.id,
                    EdgeType.ANNOTATED_WITH,
                    parameter=f"**{node.args.kwarg.arg}",
                    annotation_type='kwarg'
                )

        # Content and issues
        docstring = ast.get_docstring(node)
        self.edge_builder.add_content(
            func_node.id,
            func_node.kind,
            func_node.qname,
            func_node.file,
            code=self.node_builder.slice_text(node),
            docstring=docstring or ""
        )
        self._detect_issues(node, func_node)

        self.generic_visit(node)
    
    def visit_Assign(self, node: ast.Assign):
        """Handle assignment statements."""
        self._handle_assignment(targets=node.targets, node=node)
        self.generic_visit(node)
    
    def visit_AnnAssign(self, node: ast.AnnAssign):
        """Handle annotated assignment statements."""
        self._handle_assignment(targets=[node.target], node=node)
        self.generic_visit(node)
    
    def _handle_assignment(self, targets: List[ast.expr], node: ast.AST):
        """Handle variable assignments at module/class/function scope."""
        current_scope = self.scope_stack[-1]

        # Check if RHS is a class instantiation
        value_node = None
        instantiated_class_node = None
        
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            if isinstance(node.value, ast.Call):
                value_node = node.value
        elif isinstance(node, ast.AnnAssign) and node.value:
            if isinstance(node.value, ast.Call):
                value_node = node.value
        
        # If we have a Call node, check if it's instantiating a class
        if value_node:
            call_target_qname = self._expr_to_qname(value_node.func)
            if call_target_qname:
                is_class_inst = self._is_class_reference(call_target_qname)
                
                if is_class_inst:
                    parts = call_target_qname.split('.')
                    base_name = parts[-1]
                    resolved = self._resolve_imported_entity(base_name)
                    
                    if resolved:
                        internal_qname, kind = resolved
                        if kind == NodeKind.CLASS:
                            instantiated_class_node = self.node_builder.ensure_node(
                                self.node_builder.mk_node(kind, internal_qname, base_name, None)
                            )
                    else:
                        instantiated_class_node = self.node_builder.external_node(call_target_qname)

        # Determine if we're in a function scope (local variable)
        enclosing_function = self._find_enclosing_callable(node)
        
        for target in targets:
            for name in self._extract_names(target):
                qname = f"{current_scope}.{name}"
                var_node = self.node_builder.ensure_node(
                    self.node_builder.mk_node(NodeKind.VARIABLE, qname, name, node)
                )

                # Link variable to its containing scope
                if enclosing_function:  # Function/method scope (local variable)
                    self.edge_builder.add_edge(
                        enclosing_function.id,
                        var_node.id,
                        EdgeType.DECLARES,
                        context='local_variable'
                    )
                    logger.debug(
                        f"Linked local variable '{name}' to function '{enclosing_function.qname}'"
                    )
                elif "." in current_scope:  # Class scope (attribute)
                    class_qname = current_scope
                    # Try to find the class node in the current analysis
                    class_node = next(
                        (n for n in self.node_builder.nodes.values() 
                         if n.qname == class_qname and n.kind == NodeKind.CLASS),
                        None
                    )
                    
                    if not class_node:
                        # Try symbol table
                        class_node = self.node_builder.symbol_table.get(class_qname)
                    
                    if class_node:
                        self.edge_builder.add_edge(var_node.id, class_node.id, EdgeType.MEMBER_OF)
                        logger.debug(
                            f"Linked class attribute '{name}' to class '{class_qname}'"
                        )
                    else:
                        # This shouldn't happen, but log it clearly
                        logger.error(
                            f"Failed to find class node for '{class_qname}' when linking attribute '{name}'. "
                            f"Available classes: {[n.qname for n in self.node_builder.nodes.values() if n.kind == NodeKind.CLASS]}"
                        )
                        # Still create edge to ensure connectivity (validator will catch if needed)
                        target_node = self.node_builder.external_node(class_qname)
                        self.edge_builder.add_edge(var_node.id, target_node.id, EdgeType.MEMBER_OF)
                else:  # Module scope (global/module-level variable)
                    self.edge_builder.add_edge(self.module_node.id, var_node.id, EdgeType.DECLARES)
                    self.edge_builder.add_edge(var_node.id, self.module_node.id, EdgeType.DEFINES)

                # If this variable holds a class instance
                if instantiated_class_node:
                    self.edge_builder.add_edge(
                        var_node.id,
                        instantiated_class_node.id,
                        EdgeType.INSTANCE_OF,
                        assigned_at_line=getattr(node, 'lineno', 0)
                    )

                # Track type annotation
                if isinstance(node, ast.AnnAssign) and node.annotation:
                    annotation_qname = self._expr_to_qname(node.annotation)
                    if annotation_qname:
                        annotation_node = self.node_builder.external_node(annotation_qname)
                        self.edge_builder.add_edge(
                            var_node.id,
                            annotation_node.id,
                            EdgeType.ANNOTATED_WITH,
                            annotation_type='variable'
                        )

                self.edge_builder.add_content(
                    var_node.id,
                    var_node.kind,
                    var_node.qname,
                    var_node.file,
                    code=self.node_builder.slice_text(node),
                    docstring=""
                )
    
    def visit_Call(self, node: ast.Call):
        """Handle function calls and class instantiations."""
        caller = self._find_enclosing_callable(node)
        target_qname = self._expr_to_qname(node.func)

        lineno = getattr(node, 'lineno', 0)
        col_offset = getattr(node, 'col_offset', 0)

        if caller and target_qname:
            is_class_instantiation = self._is_class_reference(target_qname)
            
            parts = target_qname.split('.')
            base_name = parts[-1]
            resolved = self._resolve_imported_entity(base_name)
            
            if resolved:
                internal_qname, kind = resolved
                # Use the helper to get or create node
                target_node = self.node_builder.external_node(internal_qname)
                is_class_instantiation = (target_node.kind == NodeKind.CLASS)
            else:
                target_node = self.node_builder.external_node(target_qname)
            
            if is_class_instantiation:
                self.edge_builder.add_edge(
                    caller.id,
                    target_node.id,
                    EdgeType.INSTANTIATES,
                    line=lineno,
                    col=col_offset,
                    num_args=len(node.args),
                    num_kwargs=len(node.keywords),
                    context='constructor'
                )
            else:
                self.edge_builder.add_edge(
                    caller.id,
                    target_node.id,
                    EdgeType.CALLS,
                    line=lineno,
                    col=col_offset,
                    num_args=len(node.args),
                    num_kwargs=len(node.keywords)
                )
        elif target_qname and self.module_node:
            is_class_instantiation = self._is_class_reference(target_qname)
            
            parts = target_qname.split('.')
            base_name = parts[-1]
            resolved = self._resolve_imported_entity(base_name)
            
            if resolved:
                internal_qname, kind = resolved
                # Use the helper to get or create node
                target_node = self.node_builder.external_node(internal_qname)
                is_class_instantiation = (target_node.kind == NodeKind.CLASS)
            else:
                target_node = self.node_builder.external_node(target_qname)
            
            if is_class_instantiation:
                self.edge_builder.add_edge(
                    self.module_node.id,
                    target_node.id,
                    EdgeType.INSTANTIATES,
                    line=lineno,
                    col=col_offset,
                    num_args=len(node.args),
                    num_kwargs=len(node.keywords),
                    context='module_level_constructor'
                )
            else:
                self.edge_builder.add_edge(
                    self.module_node.id,
                    target_node.id,
                    EdgeType.CALLS,
                    line=lineno,
                    col=col_offset,
                    num_args=len(node.args),
                    num_kwargs=len(node.keywords),
                    context='module_level'
                )

        self.generic_visit(node)
    
    def visit_Name(self, node: ast.Name):
        """Handle name references."""
        if isinstance(node.ctx, ast.Load):
            builtins = {
                'None', 'True', 'False', 'self', 'cls', '__name__', '__file__',
                'int', 'str', 'float', 'bool', 'list', 'dict', 'tuple', 'set',
                'len', 'range', 'print', 'type', 'object', 'super', 'property',
                'staticmethod', 'classmethod', 'Exception', 'ValueError',
                'TypeError', 'KeyError', 'AttributeError', 'IndexError'
            }
            
            if node.id in builtins:
                self.generic_visit(node)
                return

            parent = getattr(node, '_parent', None)
            if parent and isinstance(parent, ast.Call) and parent.func == node:
                self.generic_visit(node)
                return

            caller = self._find_enclosing_callable(node)

            resolved = self.imports.resolve(node.id)
            if resolved:
                target_qname = resolved
            else:
                potential_qname = f"{self.module_qname}.{node.id}"
                if potential_qname in self.node_builder.symbol_table:
                    target_qname = potential_qname
                else:
                    target_qname = f"{self.module_qname}.{node.id}"

            resolved_entity = self._resolve_imported_entity(node.id)
            
            if resolved_entity:
                internal_qname, kind = resolved_entity
                target_node = self.node_builder.ensure_node(
                    self.node_builder.mk_node(kind, internal_qname, node.id, None)
                )
                
                if kind == NodeKind.CLASS:
                    edge_type = EdgeType.REFERENCES
                    context = 'class_reference'
                else:
                    edge_type = EdgeType.USES
                    context = 'function_reference'
            else:
                is_class = self._is_class_reference(target_qname)
                edge_type = EdgeType.REFERENCES if is_class else EdgeType.USES
                context = 'class_reference' if is_class else 'name_reference'
                target_node = self.node_builder.external_node(target_qname)

            lineno = getattr(node, 'lineno', 0)
            col_offset = getattr(node, 'col_offset', 0)

            if caller:
                self.edge_builder.add_edge(
                    caller.id,
                    target_node.id,
                    edge_type,
                    name=node.id,
                    line=lineno,
                    col=col_offset,
                    context=context
                )
            elif self.module_node:
                self.edge_builder.add_edge(
                    self.module_node.id,
                    target_node.id,
                    edge_type,
                    name=node.id,
                    line=lineno,
                    col=col_offset,
                    context='module_level'
                )

        self.generic_visit(node)
    
    def visit_Attribute(self, node: ast.Attribute):
        """Handle attribute access."""
        if isinstance(node.ctx, ast.Load):
            parent = getattr(node, '_parent', None)
            if parent and isinstance(parent, ast.Call) and parent.func == node:
                self.generic_visit(node)
                return

            full_qname = self._expr_to_qname(node)

            if full_qname:
                caller = self._find_enclosing_callable(node)
                target_node = self.node_builder.external_node(full_qname)

                lineno = getattr(node, 'lineno', 0)
                col_offset = getattr(node, 'col_offset', 0)

                if caller:
                    self.edge_builder.add_edge(
                        caller.id,
                        target_node.id,
                        EdgeType.USES,
                        attribute=node.attr,
                        line=lineno,
                        col=col_offset,
                        context='attribute_access'
                    )
                elif self.module_node:
                    self.edge_builder.add_edge(
                        self.module_node.id,
                        target_node.id,
                        EdgeType.USES,
                        attribute=node.attr,
                        line=lineno,
                        col=col_offset,
                        context='module_level_attribute'
                    )

        self.generic_visit(node)
    
    def visit_Compare(self, node: ast.Compare):
        """Handle comparison operations."""
        caller = self._find_enclosing_callable(node)
        
        if isinstance(node.left, ast.Name):
            left_qname = self._expr_to_qname(node.left)
            if left_qname and caller:
                target_node = self.node_builder.external_node(left_qname)
                self.edge_builder.add_edge(
                    caller.id,
                    target_node.id,
                    EdgeType.REFERENCES,
                    context='comparison',
                    line=getattr(node, 'lineno', 0)
                )
        
        for comparator in node.comparators:
            if isinstance(comparator, ast.Name):
                comp_qname = self._expr_to_qname(comparator)
                if comp_qname and caller:
                    target_node = self.node_builder.external_node(comp_qname)
                    self.edge_builder.add_edge(
                        caller.id,
                        target_node.id,
                        EdgeType.REFERENCES,
                        context='comparison',
                        line=getattr(node, 'lineno', 0)
                    )
        
        self.generic_visit(node)
    
    def visit_Return(self, node: ast.Return):
        """Handle return statements."""
        if node.value:
            caller = self._find_enclosing_callable(node)
            
            if isinstance(node.value, (ast.Name, ast.Attribute)):
                return_qname = self._expr_to_qname(node.value)
                if return_qname and caller:
                    target_node = self.node_builder.external_node(return_qname)
                    self.edge_builder.add_edge(
                        caller.id,
                        target_node.id,
                        EdgeType.REFERENCES,
                        context='return_value',
                        line=getattr(node, 'lineno', 0)
                    )
        
        self.generic_visit(node)
    
    def visit_Raise(self, node: ast.Raise):
        """Handle raise statements."""
        if node.exc:
            exc_qname = self._expr_to_qname(node.exc)
            if exc_qname:
                caller = self._find_enclosing_callable(node)
                exc_node = self.node_builder.external_node(exc_qname)

                if caller:
                    self.edge_builder.add_edge(
                        caller.id,
                        exc_node.id,
                        EdgeType.RAISES,
                        line=getattr(node, 'lineno', 0),
                        col=getattr(node, 'col_offset', 0)
                    )

        self.generic_visit(node)
    
    def get_issues(self) -> List[Issue]:
        """Get all detected issues."""
        return self.issues
    
    # Implement abstract methods from BaseASTVisitor
    def visit(self, node: Any) -> None:
        """
        Visit the AST tree and extract information.
        
        This method implements the abstract method from BaseASTVisitor.
        For Python AST, we use the built-in ast.NodeVisitor infrastructure.
        This serves as the entry point that starts the tree traversal.
        
        Args:
            node: The root node of the AST (named 'node' to match ast.NodeVisitor)
        """
        # Use ast.NodeVisitor's visit method to start traversal
        # This will call visit_Module, visit_ClassDef, etc.
        ast.NodeVisitor.visit(self, node)
    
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
