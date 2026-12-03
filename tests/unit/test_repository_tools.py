from pathlib import Path

import pytest

from backend.config import get_settings
from backend.core.exceptions import InvalidInputError
from backend.database.connection import (
    database_connection,
    initialize_database,
)
from backend.tools.registry import ToolPermissionError, ToolRegistry
from backend.tools.repository_tools import register_repository_tools


@pytest.fixture
def repository_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    database_path = tmp_path / "test.db"
    workspace_dir = tmp_path / "workspaces"

    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    monkeypatch.setenv("WORKSPACE_DIR", str(workspace_dir))
    get_settings.cache_clear()

    initialize_database()

    repository_id = "test-repository"
    root = workspace_dir / "repos" / repository_id
    root.mkdir(parents=True)

    (root / "README.md").write_bytes(b"# Example\n")
    (root / ".env").write_bytes(b"SECRET=do-not-read\n")

    source_dir = root / "src"
    source_dir.mkdir()

    (source_dir / "main.py").write_bytes(b"print('hello')\n")

    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO repositories (
                id, name, url, status, commit_sha, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                repository_id,
                "example",
                "https://github.com/example/project",
                "ready",
                "a" * 40,
                "2025-01-01T00:00:00Z",
            ),
        )

    registry = ToolRegistry()
    register_repository_tools(
        registry,
        repository_id=repository_id,
    )

    yield registry

    get_settings.cache_clear()


def test_list_root_files(repository_registry: ToolRegistry):
    result = repository_registry.invoke(
        agent_name="researcher",
        tool_name="list_files",
    )

    names = {entry["name"] for entry in result["entries"]}

    assert "README.md" in names
    assert "src" in names
    assert ".env" not in names


def test_list_nested_directory(repository_registry: ToolRegistry):
    result = repository_registry.invoke(
        agent_name="researcher",
        tool_name="list_files",
        arguments={"path": "src"},
    )

    assert result["path"] == "src"
    assert result["entries"] == [
        {
            "name": "main.py",
            "path": "src/main.py",
            "type": "file",
        }
    ]


def test_read_file(repository_registry: ToolRegistry):
    result = repository_registry.invoke(
        agent_name="coder",
        tool_name="read_file",
        arguments={"path": "src/main.py"},
    )

    assert result["path"] == "src/main.py"
    assert result["content"] == "print('hello')\n"
    assert result["language"] == "python"


def test_metadata_does_not_return_content(
    repository_registry: ToolRegistry,
):
    result = repository_registry.invoke(
        agent_name="reviewer",
        tool_name="get_file_metadata",
        arguments={"path": "src/main.py"},
    )

    assert result["path"] == "src/main.py"
    assert result["size_bytes"] == len(b"print('hello')\n")
    assert len(result["hash"]) == 64
    assert "content" not in result


def test_repository_structure(repository_registry: ToolRegistry):
    result = repository_registry.invoke(
        agent_name="repository_analyst",
        tool_name="get_repository_structure",
    )

    assert result["repository"]["id"] == "test-repository"
    assert result["root"]["path"] == ""


def test_unauthorized_agent_is_denied(
    repository_registry: ToolRegistry,
):
    with pytest.raises(ToolPermissionError):
        repository_registry.invoke(
            agent_name="unknown_agent",
            tool_name="read_file",
            arguments={"path": "src/main.py"},
        )


def test_path_traversal_is_rejected(
    repository_registry: ToolRegistry,
):
    with pytest.raises(InvalidInputError):
        repository_registry.invoke(
            agent_name="researcher",
            tool_name="read_file",
            arguments={"path": "../test.db"},
        )


def test_excluded_file_is_rejected(
    repository_registry: ToolRegistry,
):
    with pytest.raises(InvalidInputError):
        repository_registry.invoke(
            agent_name="researcher",
            tool_name="read_file",
            arguments={"path": ".env"},
        )


def test_agent_cannot_supply_another_repository_id(
    repository_registry: ToolRegistry,
):
    with pytest.raises(TypeError):
        repository_registry.invoke(
            agent_name="researcher",
            tool_name="read_file",
            arguments={
                "repository_id": "another-repository",
                "path": "src/main.py",
            },
        )


def test_empty_repository_id_is_rejected():
    registry = ToolRegistry()

    with pytest.raises(ValueError, match="repository_id"):
        register_repository_tools(registry, repository_id=" ")