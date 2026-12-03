from pathlib import Path

import pytest

from backend.repository.project_detector import detect_project


def write_file(root: Path, relative_path: str, content: str) -> None:
    """Create UTF-8 fixture content with consistent newline bytes."""
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8"))


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    root.mkdir()
    return root


def test_detects_python_project(repository: Path):
    write_file(
        repository,
        "requirements.txt",
        "fastapi>=0.115\npytest>=8\n",
    )
    write_file(repository, "backend/main.py", "print('hello')\n")
    write_file(repository, "tests/test_main.py", "def test_ok(): pass\n")
    write_file(repository, "README.md", "# Example\n")

    result = detect_project(repository)

    assert result["languages"] == ["Python"]
    assert result["frameworks"] == ["FastAPI"]
    assert result["package_managers"] == ["pip"]
    assert result["test_frameworks"] == ["pytest"]
    assert "backend/main.py" in result["entry_points"]
    assert result["total_files"] == 4
    assert result["evidence"]["framework:FastAPI"] == [
        "requirements.txt"
    ]


def test_detects_javascript_project(repository: Path):
    write_file(
        repository,
        "frontend/package.json",
        """
        {
          "dependencies": {
            "react": "^18.0.0",
            "next": "^14.0.0"
          },
          "devDependencies": {
            "vitest": "^1.0.0"
          }
        }
        """,
    )
    write_file(repository, "frontend/package-lock.json", "{}\n")
    write_file(repository, "frontend/src/main.jsx", "export default 1;\n")

    result = detect_project(repository)

    assert "JavaScript" in result["languages"]
    assert result["frameworks"] == ["Next.js", "React"]
    assert result["package_managers"] == ["npm"]
    assert result["test_frameworks"] == ["Vitest"]
    assert "frontend/src/main.jsx" in result["entry_points"]


def test_detects_pyproject_dependencies(repository: Path):
    write_file(
        repository,
        "pyproject.toml",
        """
[project]
name = "example"
version = "0.1.0"
dependencies = ["flask>=3"]

[project.optional-dependencies]
test = ["pytest>=8"]
""",
    )

    result = detect_project(repository)

    assert result["frameworks"] == ["Flask"]
    assert result["test_frameworks"] == ["pytest"]
    assert result["package_managers"] == ["Python packaging"]


def test_detects_poetry_dependencies(repository: Path):
    write_file(
        repository,
        "pyproject.toml",
        """
[tool.poetry]
name = "example"
version = "0.1.0"

[tool.poetry.dependencies]
python = "^3.10"
django = "^5"

[tool.poetry.group.dev.dependencies]
pytest = "^8"
""",
    )
    write_file(repository, "poetry.lock", "# fixture\n")

    result = detect_project(repository)

    assert result["frameworks"] == ["Django"]
    assert result["test_frameworks"] == ["pytest"]
    assert "Poetry" in result["package_managers"]


def test_detects_build_tools(repository: Path):
    write_file(repository, "pom.xml", "<project />\n")
    write_file(repository, "Dockerfile", "FROM python:3.12\n")

    result = detect_project(repository)

    assert result["build_tools"] == ["Docker", "Maven"]


def test_ignores_excluded_directories(repository: Path):
    write_file(repository, "main.py", "pass\n")
    write_file(
        repository,
        "node_modules/example/package.json",
        '{"dependencies": {"react": "1"}}',
    )

    result = detect_project(repository)

    assert result["total_files"] == 1
    assert result["frameworks"] == []
    assert result["languages"] == ["Python"]


def test_invalid_manifest_does_not_crash(repository: Path):
    write_file(repository, "package.json", "{ invalid json")
    write_file(repository, "pyproject.toml", "[invalid")

    result = detect_project(repository)

    assert result["frameworks"] == []
    assert result["test_frameworks"] == []
    assert result["total_files"] == 2


def test_requirements_comments_do_not_create_detections(repository: Path):
    write_file(
        repository,
        "requirements.txt",
        "# fastapi\n"
        "-r other-requirements.txt\n"
        "requests>=2\n",
    )

    result = detect_project(repository)

    assert "FastAPI" not in result["frameworks"]


def test_nonexistent_root_is_rejected(tmp_path: Path):
    with pytest.raises(ValueError, match="existing directory"):
        detect_project(tmp_path / "missing")