from __future__ import annotations

import json
import os
import re
from pathlib import Path

try:
    # Python 3.11+
    import tomllib
except ModuleNotFoundError:
    # Python 3.10
    import tomli as tomllib

from backend.repository.file_filter import check_entry


LANGUAGE_BY_EXTENSION = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".go": "Go",
    ".rs": "Rust",
    ".c": "C",
    ".h": "C/C++",
    ".cpp": "C++",
    ".cc": "C++",
    ".cs": "C#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".swift": "Swift",
    ".kt": "Kotlin",
}

# Keys are normalized dependency names.
FRAMEWORK_DEPENDENCIES = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "react": "React",
    "next": "Next.js",
    "vue": "Vue",
    "express": "Express",
    "@angular/core": "Angular",
}

TEST_DEPENDENCIES = {
    "pytest": "pytest",
    "jest": "Jest",
    "vitest": "Vitest",
    "mocha": "Mocha",
}

PACKAGE_MANAGER_FILES = {
    "requirements.txt": "pip",
    "pyproject.toml": "Python packaging",
    "poetry.lock": "Poetry",
    "pipfile": "Pipenv",
    "pipfile.lock": "Pipenv",
    "package-lock.json": "npm",
    "npm-shrinkwrap.json": "npm",
    "yarn.lock": "Yarn",
    "pnpm-lock.yaml": "pnpm",
    "go.mod": "Go modules",
    "cargo.lock": "Cargo",
}

BUILD_TOOL_FILES = {
    "pom.xml": "Maven",
    "build.gradle": "Gradle",
    "build.gradle.kts": "Gradle",
    "makefile": "Make",
    "dockerfile": "Docker",
}

ENTRY_POINT_NAMES = {
    "main.py",
    "app.py",
    "manage.py",
    "main.go",
    "main.rs",
    "main.jsx",
    "main.tsx",
    "index.js",
    "index.ts",
    "app.js",
    "app.ts",
}

# We only read small, explicitly recognized manifest types.
MAX_MANIFEST_SIZE_BYTES = 1_048_576

# Extract the name at the start of a requirements-style line.
# This is deliberately conservative; complex requirement syntax may be skipped.
REQUIREMENT_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)")


def _normalize_dependency(name: str) -> str:
    """Normalize common Python dependency name variations."""
    if name.startswith("@"):
        # Preserve scoped JavaScript names such as @angular/core.
        return name.strip().lower()

    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _read_text(path: Path) -> str | None:
    """
    Read a small UTF-8 manifest.

    Return None if the file disappears, cannot be read, is too large,
    or is not UTF-8.
    """
    try:
        with path.open("rb") as file:
            raw = file.read(MAX_MANIFEST_SIZE_BYTES + 1)

        if len(raw) > MAX_MANIFEST_SIZE_BYTES:
            return None

        return raw.decode("utf-8")

    except (OSError, UnicodeDecodeError):
        return None


def _requirements_dependencies(content: str) -> set[str]:
    """Extract simple package names from a requirements-style file."""
    dependencies: set[str] = set()

    for raw_line in content.splitlines():
        line = raw_line.strip()

        if (
            not line
            or line.startswith("#")
            or line.startswith("-")
            or "://" in line
        ):
            continue

        match = REQUIREMENT_NAME.match(line)

        if match:
            dependencies.add(_normalize_dependency(match.group(1)))

    return dependencies


def _package_json_dependencies(content: str) -> set[str]:
    """Extract dependency names from a package.json file."""
    try:
        document = json.loads(content)
    except json.JSONDecodeError:
        return set()

    if not isinstance(document, dict):
        return set()

    dependencies: set[str] = set()

    for section_name in (
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
    ):
        section = document.get(section_name)

        if not isinstance(section, dict):
            continue

        for name in section:
            if isinstance(name, str):
                dependencies.add(_normalize_dependency(name))

    return dependencies


def _pyproject_dependencies(content: str) -> set[str]:
    """
    Extract common PEP 621 and Poetry dependency declarations.

    Dynamic dependencies and dependency files referenced indirectly are
    not resolved in this first version.
    """
    try:
        document = tomllib.loads(content)
    except (ValueError, TypeError):
        return set()

    if not isinstance(document, dict):
        return set()

    dependencies: set[str] = set()

    project = document.get("project")

    if isinstance(project, dict):
        direct = project.get("dependencies", [])

        if isinstance(direct, list):
            for item in direct:
                if isinstance(item, str):
                    match = REQUIREMENT_NAME.match(item.strip())
                    if match:
                        dependencies.add(
                            _normalize_dependency(match.group(1))
                        )

        optional = project.get("optional-dependencies", {})

        if isinstance(optional, dict):
            for group in optional.values():
                if isinstance(group, list):
                    for item in group:
                        if isinstance(item, str):
                            match = REQUIREMENT_NAME.match(item.strip())
                            if match:
                                dependencies.add(
                                    _normalize_dependency(match.group(1))
                                )

    tool = document.get("tool", {})
    poetry = tool.get("poetry", {}) if isinstance(tool, dict) else {}

    if isinstance(poetry, dict):
        sections = [
            poetry.get("dependencies", {}),
            poetry.get("dev-dependencies", {}),
        ]

        groups = poetry.get("group", {})

        if isinstance(groups, dict):
            for group in groups.values():
                if isinstance(group, dict):
                    sections.append(group.get("dependencies", {}))

        for section in sections:
            if isinstance(section, dict):
                for name in section:
                    if isinstance(name, str) and name.lower() != "python":
                        dependencies.add(_normalize_dependency(name))

    return dependencies


def _manifest_dependencies(path: Path) -> set[str]:
    """Read recognized dependency manifests without executing them."""
    filename = path.name.lower()

    if filename == "package.json":
        parser = _package_json_dependencies
    elif filename == "pyproject.toml":
        parser = _pyproject_dependencies
    elif filename.startswith("requirements") and filename.endswith(".txt"):
        parser = _requirements_dependencies
    else:
        return set()

    content = _read_text(path)

    if content is None:
        return set()

    return parser(content)


def detect_project(
    repository_root: Path,
    *,
    max_file_size_bytes: int = 1_048_576,
) -> dict:
    """
    Inspect filtered repository files and return evidence-based metadata.

    The root must be an existing directory. The detector does not execute
    project commands or import repository code.

    Detection is approximate: unsupported manifests, aliases, and dynamic
    configuration may not be recognized.
    """
    root = Path(repository_root)

    if root.is_symlink() or not root.is_dir():
        raise ValueError("repository_root must be an existing directory.")

    root = root.resolve()

    languages: set[str] = set()
    frameworks: set[str] = set()
    package_managers: set[str] = set()
    test_frameworks: set[str] = set()
    build_tools: set[str] = set()
    entry_points: set[str] = set()

    # Each detection is linked to files that support it.
    evidence: dict[str, set[str]] = {}

    total_files = 0

    def add_evidence(category: str, value: str, path: str) -> None:
        key = f"{category}:{value}"
        evidence.setdefault(key, set()).add(path)

    for directory, directory_names, file_names in os.walk(
        root,
        followlinks=False,
    ):
        current_directory = Path(directory)

        # Prune excluded directories before os.walk descends into them.
        allowed_directories = []

        for directory_name in sorted(directory_names):
            directory_path = current_directory / directory_name

            result = check_entry(
                root,
                directory_path,
                max_file_size_bytes=max_file_size_bytes,
            )

            if result.allowed:
                allowed_directories.append(directory_name)

        directory_names[:] = allowed_directories

        for file_name in sorted(file_names):
            file_path = current_directory / file_name

            result = check_entry(
                root,
                file_path,
                max_file_size_bytes=max_file_size_bytes,
            )

            if not result.allowed:
                continue

            relative_path = file_path.relative_to(root).as_posix()
            filename = file_path.name.lower()
            suffix = file_path.suffix.lower()

            total_files += 1

            language = LANGUAGE_BY_EXTENSION.get(suffix)

            if language:
                languages.add(language)
                add_evidence("language", language, relative_path)

            package_manager = PACKAGE_MANAGER_FILES.get(filename)

            if package_manager:
                package_managers.add(package_manager)
                add_evidence(
                    "package_manager",
                    package_manager,
                    relative_path,
                )

            build_tool = BUILD_TOOL_FILES.get(filename)

            if build_tool:
                build_tools.add(build_tool)
                add_evidence("build_tool", build_tool, relative_path)

            if filename in ENTRY_POINT_NAMES:
                entry_points.add(relative_path)

            for dependency in _manifest_dependencies(file_path):
                framework = FRAMEWORK_DEPENDENCIES.get(dependency)

                if framework:
                    frameworks.add(framework)
                    add_evidence("framework", framework, relative_path)

                test_framework = TEST_DEPENDENCIES.get(dependency)

                if test_framework:
                    test_frameworks.add(test_framework)
                    add_evidence(
                        "test_framework",
                        test_framework,
                        relative_path,
                    )

            # A configuration file is evidence of pytest configuration,
            # although it does not prove pytest is installed.
            if filename == "pytest.ini":
                test_frameworks.add("pytest")
                add_evidence("test_framework", "pytest", relative_path)

    return {
        "languages": sorted(languages),
        "frameworks": sorted(frameworks),
        "package_managers": sorted(package_managers),
        "test_frameworks": sorted(test_frameworks),
        "build_tools": sorted(build_tools),
        "entry_points": sorted(entry_points),
        "total_files": total_files,
        "evidence": {
            key: sorted(paths)
            for key, paths in sorted(evidence.items())
        },
    }