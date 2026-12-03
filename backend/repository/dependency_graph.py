from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Iterable

import networkx as nx


# Extensions supported by the current parser.
JAVASCRIPT_EXTENSIONS = (
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
)


@dataclass
class DependencyGraph:
    """
    A file-level dependency graph and imports that could not be resolved.

    Graph edge direction:

        importing file -> imported file
    """

    graph: nx.DiGraph
    unresolved_imports: list[dict[str, Any]]

    def dependencies_of(self, file_path: str) -> list[str]:
        """Return files directly imported by file_path."""
        if file_path not in self.graph:
            return []

        return sorted(self.graph.successors(file_path))

    def importers_of(self, file_path: str) -> list[str]:
        """Return files that directly import file_path."""
        if file_path not in self.graph:
            return []

        return sorted(self.graph.predecessors(file_path))

    def affected_files(self, file_path: str) -> list[str]:
        """
        Return direct and indirect importers of file_path.

        The changed file itself is not included.
        """
        if file_path not in self.graph:
            return []

        return sorted(nx.ancestors(self.graph, file_path))


def _python_module_map(paths: Iterable[str]) -> dict[str, str]:
    """
    Map repository-relative Python paths to importable-looking module names.

    Examples:
        backend/payment.py          -> backend.payment
        backend/services/__init__.py -> backend.services

    This uses the repository root as the module root. Projects using a
    configured source root such as `src/` may need additional resolution
    rules later.
    """
    modules: dict[str, str] = {}

    for path in sorted(paths):
        if not path.endswith(".py"):
            continue

        parsed = PurePosixPath(path)
        parts = list(parsed.parts)

        if not parts:
            continue

        if parts[-1] == "__init__.py":
            module_parts = parts[:-1]
        else:
            module_parts = [*parts[:-1], parsed.stem]

        if module_parts:
            modules[".".join(module_parts)] = path

    return modules


def _python_package_for_file(file_path: str) -> list[str]:
    """
    Return the package components containing a Python file.

    Examples:
        backend/routes/order.py       -> ["backend", "routes"]
        backend/routes/__init__.py    -> ["backend", "routes"]
        main.py                       -> []
    """
    path = PurePosixPath(file_path)

    if path.name == "__init__.py":
        return list(path.parent.parts)

    return list(path.parent.parts)


def _resolve_python_import(
    importer_path: str,
    import_record: dict[str, Any],
    modules: dict[str, str],
) -> str | None:
    """
    Resolve a simple Python import to one repository file.

    For `from package import item`, try `package.item` first, then the
    package itself. The fallback is approximate: `item` may be a symbol
    rather than a submodule.

    External or ambiguous imports remain unresolved.
    """
    module = import_record.get("module")
    imported_name = import_record.get("name")
    level = import_record.get("level", 0)

    if module is not None and not isinstance(module, str):
        return None

    if imported_name is not None and not isinstance(imported_name, str):
        return None

    if isinstance(level, bool) or not isinstance(level, int) or level < 0:
        return None

    module_parts = module.split(".") if module else []

    if level:
        package = _python_package_for_file(importer_path)

        # In Python, level 1 means the current package, level 2 its parent.
        parents_to_remove = level - 1

        if not package or parents_to_remove >= len(package):
            return None

        base_parts = package[: len(package) - parents_to_remove]
        base_parts.extend(module_parts)
    else:
        base_parts = module_parts

    candidates: list[str] = []

    if imported_name and imported_name != "*":
        candidates.append(".".join([*base_parts, imported_name]))

    if base_parts:
        candidates.append(".".join(base_parts))

    for candidate in candidates:
        target = modules.get(candidate)

        if target is not None:
            return target

    return None


def _normalize_relative_path(parts: Iterable[str]) -> str | None:
    """
    Normalize POSIX path components without accessing the filesystem.

    Return None if traversal would escape the repository root.
    """
    normalized: list[str] = []

    for part in parts:
        if part in {"", "."}:
            continue

        if part == "..":
            if not normalized:
                return None

            normalized.pop()
        else:
            normalized.append(part)

    return "/".join(normalized)


def _resolve_javascript_import(
    importer_path: str,
    module: str,
    paths: set[str],
) -> str | None:
    """
    Resolve relative JavaScript/TypeScript imports to known source files.

    Package imports and configured aliases are left unresolved.
    """
    if not module.startswith(("./", "../")):
        return None

    parent_parts = PurePosixPath(importer_path).parent.parts
    module_parts = PurePosixPath(module).parts

    base = _normalize_relative_path((*parent_parts, *module_parts))

    if not base:
        return None

    candidates = [base]

    if not PurePosixPath(base).suffix:
        candidates.extend(base + extension for extension in JAVASCRIPT_EXTENSIONS)
        candidates.extend(
            f"{base}/index{extension}"
            for extension in JAVASCRIPT_EXTENSIONS
        )

    for candidate in candidates:
        if candidate in paths:
            return candidate

    return None


def build_dependency_graph(
    parsed_files: Iterable[dict[str, Any]],
) -> DependencyGraph:
    """
    Build a file-level graph from Step 3.7 parser results.

    Only files with status "ok" or "partial" are included. An unresolved
    import is recorded for later inspection; it does not create a graph edge.

    Call expressions and symbol-to-symbol relationships are not resolved in
    this initial version.
    """
    accepted: list[dict[str, Any]] = []

    for result in parsed_files:
        if not isinstance(result, dict):
            continue

        if result.get("status") not in {"ok", "partial"}:
            continue

        path = result.get("file")

        if isinstance(path, str) and path:
            accepted.append(result)

    paths = {result["file"] for result in accepted}
    python_modules = _python_module_map(paths)

    graph = nx.DiGraph()
    graph.add_nodes_from(sorted(paths))

    unresolved_imports: list[dict[str, Any]] = []

    for result in accepted:
        importer = result["file"]
        language = result.get("language")
        imports = result.get("imports", [])

        if not isinstance(imports, list):
            continue

        for import_record in imports:
            if not isinstance(import_record, dict):
                continue

            target: str | None = None
            module = import_record.get("module")

            if language == "python":
                target = _resolve_python_import(
                    importer,
                    import_record,
                    python_modules,
                )

            elif language in {"javascript", "typescript", "tsx"}:
                if isinstance(module, str):
                    target = _resolve_javascript_import(
                        importer,
                        module,
                        paths,
                    )

            if target is None:
                unresolved_imports.append(
                    {
                        "file": importer,
                        "module": module,
                        "name": import_record.get("name"),
                        "line": import_record.get("line"),
                    }
                )
                continue

            if target != importer:
                graph.add_edge(importer, target)

    return DependencyGraph(
        graph=graph,
        unresolved_imports=unresolved_imports,
    )