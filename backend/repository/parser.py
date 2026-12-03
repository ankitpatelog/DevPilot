from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from tree_sitter_language_pack import get_parser


# Supported extensions for this first version.
LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
}


def _empty_result(path: str, language: str | None) -> dict[str, Any]:
    """Create the common response structure for every parser."""
    return {
        "file": path,
        "language": language,
        "status": "ok",
        "classes": [],
        "functions": [],
        "methods": [],
        "imports": [],
        "calls": [],
        "errors": [],
    }


def _python_name(node: ast.AST) -> str | None:
    """
    Convert a simple Python name or attribute to text.

    Examples:
        process_payment       -> process_payment
        gateway.charge        -> gateway.charge

    Complex expressions such as factory().run are not resolved.
    """
    if isinstance(node, ast.Name):
        return node.id

    if isinstance(node, ast.Attribute):
        parent = _python_name(node.value)

        if parent is not None:
            return f"{parent}.{node.attr}"

    return None


class _PythonVisitor(ast.NodeVisitor):
    """Collect Python definitions, imports and simple calls."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result

        # Track nesting so we can distinguish a class method from a
        # top-level function or a nested function.
        self.scope: list[tuple[str, str]] = []

    def _qualified_name(self, name: str) -> str:
        parts = [scope_name for _, scope_name in self.scope]
        return ".".join([*parts, name])

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.result["classes"].append(
            {
                "name": node.name,
                "qualified_name": self._qualified_name(node.name),
                "line": node.lineno,
                "end_line": node.end_lineno or node.lineno,
            }
        )

        self.scope.append(("class", node.name))
        self.generic_visit(node)
        self.scope.pop()

    def _visit_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> None:
        record = {
            "name": node.name,
            "qualified_name": self._qualified_name(node.name),
            "line": node.lineno,
            "end_line": node.end_lineno or node.lineno,
            "is_async": isinstance(node, ast.AsyncFunctionDef),
        }

        # A function directly inside a class is a method. A function
        # nested inside a method is recorded as a function instead.
        if self.scope and self.scope[-1][0] == "class":
            record["class_name"] = self.scope[-1][1]
            self.result["methods"].append(record)
        else:
            self.result["functions"].append(record)

        self.scope.append(("function", node.name))
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.result["imports"].append(
                {
                    "module": alias.name,
                    "name": None,
                    "alias": alias.asname,
                    "level": 0,
                    "line": node.lineno,
                }
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            self.result["imports"].append(
                {
                    "module": node.module,
                    "name": alias.name,
                    "alias": alias.asname,
                    "level": node.level,
                    "line": node.lineno,
                }
            )

    def visit_Call(self, node: ast.Call) -> None:
        name = _python_name(node.func)

        if name is not None:
            self.result["calls"].append(
                {
                    "name": name,
                    "line": node.lineno,
                }
            )

        self.generic_visit(node)


def _parse_python(
    path: str,
    source: str,
) -> dict[str, Any]:
    result = _empty_result(path, "python")

    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError) as exc:
        result["status"] = "error"
        result["errors"].append(
            {
                "message": str(exc),
                "line": getattr(exc, "lineno", None),
            }
        )
        return result

    _PythonVisitor(result).visit(tree)
    return result


def _node_text(source_bytes: bytes, node: Any) -> str:
    """Get Tree-sitter node text using byte offsets."""
    return source_bytes[node.start_byte:node.end_byte].decode(
        "utf-8",
        errors="replace",
    )


def _parse_tree_sitter(
    path: str,
    source: str,
    language: str,
) -> dict[str, Any]:
    """
    Extract common JavaScript/TypeScript syntax.

    This is intentionally conservative. It does not attempt complete
    semantic resolution, and does not recognize every possible syntax form.
    """
    result = _empty_result(path, language)
    source_bytes = source.encode("utf-8")

    try:
        parser = get_parser(language)
        tree = parser.parse(source_bytes)
    except Exception as exc:
        # Grammar installation/API problems should be visible to the caller.
        result["status"] = "error"
        result["errors"].append(
            {
                "message": (
                    f"Could not initialize or run the {language} parser: "
                    f"{exc}"
                ),
                "line": None,
            }
        )
        return result

    if tree.root_node.has_error:
        result["status"] = "partial"
        result["errors"].append(
            {
                "message": "Tree-sitter reported a syntax error.",
                "line": None,
            }
        )

    class_types = {
        "class_declaration",
    }

    function_types = {
        "function_declaration",
        "generator_function_declaration",
    }

    method_types = {
        "method_definition",
    }

    # Iterative traversal avoids Python recursion limits on deeply
    # nested syntax trees.
    stack: list[tuple[Any, tuple[str, ...]]] = [(tree.root_node, ())]

    while stack:
        node, class_scope = stack.pop()
        child_scope = class_scope

        if node.type in class_types:
            name_node = node.child_by_field_name("name")

            if name_node is not None:
                name = _node_text(source_bytes, name_node)

                result["classes"].append(
                    {
                        "name": name,
                        "qualified_name": ".".join((*class_scope, name)),
                        "line": node.start_point[0] + 1,
                        "end_line": node.end_point[0] + 1,
                    }
                )

                child_scope = (*class_scope, name)

        elif node.type in function_types:
            name_node = node.child_by_field_name("name")

            if name_node is not None:
                name = _node_text(source_bytes, name_node)

                result["functions"].append(
                    {
                        "name": name,
                        "qualified_name": ".".join((*class_scope, name)),
                        "line": node.start_point[0] + 1,
                        "end_line": node.end_point[0] + 1,
                        # Tree-sitter syntax differs by grammar; this field
                        # is left unknown rather than guessed.
                        "is_async": None,
                    }
                )

        elif node.type in method_types:
            name_node = node.child_by_field_name("name")

            if name_node is not None and class_scope:
                name = _node_text(source_bytes, name_node)

                result["methods"].append(
                    {
                        "name": name,
                        "qualified_name": ".".join((*class_scope, name)),
                        "class_name": class_scope[-1],
                        "line": node.start_point[0] + 1,
                        "end_line": node.end_point[0] + 1,
                        "is_async": None,
                    }
                )

        elif node.type == "import_statement":
            source_node = node.child_by_field_name("source")

            if source_node is not None:
                module = _node_text(source_bytes, source_node)

                result["imports"].append(
                    {
                        "module": module.strip("'\""),
                        "name": None,
                        "alias": None,
                        "level": 0,
                        "line": node.start_point[0] + 1,
                    }
                )

        elif node.type == "call_expression":
            function_node = node.child_by_field_name("function")

            if function_node is not None:
                result["calls"].append(
                    {
                        "name": _node_text(source_bytes, function_node),
                        "line": node.start_point[0] + 1,
                    }
                )

        # Reverse children so the stack visits them in source order.
        for child in reversed(node.children):
            stack.append((child, child_scope))

    return result


def parse_source(path: str, source: str) -> dict[str, Any]:
    """
    Parse source text according to its file extension.

    The caller supplies the path and content. This function does not read
    from disk or execute the source code.
    """
    extension = Path(path).suffix.lower()
    language = LANGUAGE_BY_EXTENSION.get(extension)

    if language is None:
        result = _empty_result(path, None)
        result["status"] = "unsupported"
        result["errors"].append(
            {
                "message": f"Unsupported file extension: {extension or '(none)'}",
                "line": None,
            }
        )
        return result

    if language == "python":
        return _parse_python(path, source)

    return _parse_tree_sitter(path, source, language)