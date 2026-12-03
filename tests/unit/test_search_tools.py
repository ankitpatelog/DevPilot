from contextlib import contextmanager
import sqlite3

import pytest

from backend.tools.registry import ToolPermissionError, ToolRegistry
from backend.tools import search_tools


@pytest.fixture
def indexed_connection():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row

    connection.execute(
        """
        CREATE TABLE code_index_fts (
            repository_id TEXT NOT NULL,
            path TEXT NOT NULL,
            content TEXT NOT NULL
        )
        """
    )

    connection.executemany(
        """
        INSERT INTO code_index_fts (repository_id, path, content)
        VALUES (?, ?, ?)
        """,
        [
            (
                "repo-a",
                "src/app.py",
                "def start(): pass",
            ),
            (
                "repo-a",
                "README.md",
                "Installation and setup instructions.",
            ),
            (
                "repo-a",
                "docs/testing.rst",
                "Run the test suite with pytest.",
            ),
            (
                "repo-a",
                "docs/percent.txt",
                "Progress is 100% complete.",
            ),
            (
                "repo-b",
                "SECRET.md",
                "Installation information for another repository.",
            ),
        ],
    )

    yield connection
    connection.close()


@pytest.fixture
def registered_tools(monkeypatch, indexed_connection):
    repository = {
        "id": "repo-a",
        "status": "ready",
        "commit_sha": "commit-a",
    }

    @contextmanager
    def fake_database_connection():
        yield indexed_connection

    monkeypatch.setattr(
        search_tools,
        "database_connection",
        fake_database_connection,
    )
    monkeypatch.setattr(
        search_tools,
        "_get_ready_repository",
        lambda repository_id: repository,
    )
    monkeypatch.setattr(
        search_tools,
        "_require_current_index",
        lambda connection, selected_repository: None,
    )

    registry = ToolRegistry()
    search_tools.register_search_tools(
        registry,
        repository_id="repo-a",
    )

    return registry


def invoke(registry, tool_name, arguments=None, agent_name="coder"):
    return registry.invoke(
        agent_name=agent_name,
        tool_name=tool_name,
        arguments=arguments or {},
    )


def test_registers_search_tools(registered_tools):
    allowed = registered_tools.list_allowed_tools("coder")

    assert "search_code" in allowed
    assert "find_symbol" in allowed
    assert "find_related_files" in allowed
    assert "search_documentation" in allowed


def test_denies_unlisted_agent(registered_tools):
    with pytest.raises(ToolPermissionError):
        invoke(
            registered_tools,
            "search_documentation",
            {"query": "installation"},
            agent_name="unknown_agent",
        )


def test_code_search_uses_bound_repository(
    registered_tools,
    monkeypatch,
):
    calls = []

    def fake_search(connection, *, repository_id, query, limit):
        calls.append(
            {
                "repository_id": repository_id,
                "query": query,
                "limit": limit,
            }
        )
        return [{"path": "src/app.py", "score": -1.0}]

    monkeypatch.setattr(search_tools, "index_search_code", fake_search)

    result = invoke(
        registered_tools,
        "search_code",
        {"query": " start ", "limit": 5},
    )

    assert result["repository_id"] == "repo-a"
    assert result["source"] == "indexed_snapshot"
    assert result["results"][0]["path"] == "src/app.py"
    assert calls == [
        {
            "repository_id": "repo-a",
            "query": "start",
            "limit": 5,
        }
    ]


def test_symbol_search_uses_bound_repository(
    registered_tools,
    monkeypatch,
):
    calls = []

    def fake_search(connection, *, repository_id, query, limit):
        calls.append((repository_id, query, limit))
        return [
            {
                "file_path": "src/app.py",
                "name": "start",
                "symbol_type": "function",
            }
        ]

    monkeypatch.setattr(search_tools, "index_search_symbols", fake_search)

    result = invoke(
        registered_tools,
        "find_symbol",
        {"query": "start", "limit": 10},
    )

    assert calls == [("repo-a", "start", 10)]
    assert result["results"][0]["name"] == "start"


def test_related_files_uses_indexed_target_and_returns_warnings(
    registered_tools,
    monkeypatch,
):
    calls = []

    def fake_retrieve(
        connection,
        *,
        repository_id,
        query,
        target_file,
        limit,
    ):
        calls.append((repository_id, query, target_file, limit))
        return {
            "files": [
                {
                    "path": "src/app.py",
                    "score": 100,
                    "reasons": ["target file"],
                }
            ],
            "warnings": ["Graph expansion skipped."],
        }

    monkeypatch.setattr(
        search_tools,
        "retrieve_context_candidates",
        fake_retrieve,
    )

    result = invoke(
        registered_tools,
        "find_related_files",
        {"path": "src/app.py", "limit": 5},
    )

    assert calls == [
        ("repo-a", "src/app.py", "src/app.py", 5)
    ]
    assert result["results"][0]["path"] == "src/app.py"
    assert result["warnings"] == ["Graph expansion skipped."]


def test_related_files_rejects_unknown_path(registered_tools):
    with pytest.raises(ValueError, match="not present"):
        invoke(
            registered_tools,
            "find_related_files",
            {"path": "src/missing.py"},
        )


@pytest.mark.parametrize(
    "path",
    [
        "",
        "../secret.py",
        "/absolute.py",
        "src/../secret.py",
        "src//app.py",
        "src\\app.py",
        "C:/app.py",
        " src/app.py",
    ],
)
def test_related_files_rejects_invalid_paths(registered_tools, path):
    with pytest.raises(ValueError):
        invoke(
            registered_tools,
            "find_related_files",
            {"path": path},
        )


def test_documentation_search_is_repository_scoped(registered_tools):
    result = invoke(
        registered_tools,
        "search_documentation",
        {"query": "installation"},
    )

    assert result["results"] == [{"path": "README.md"}]
    assert result["repository_id"] == "repo-a"


def test_documentation_search_finds_indexed_content(registered_tools):
    result = invoke(
        registered_tools,
        "search_documentation",
        {"query": "pytest"},
    )

    assert result["results"] == [{"path": "docs/testing.rst"}]


def test_documentation_search_treats_like_wildcards_as_literals(
    registered_tools,
):
    result = invoke(
        registered_tools,
        "search_documentation",
        {"query": "%"},
    )

    assert result["results"] == [{"path": "docs/percent.txt"}]


def test_documentation_search_respects_limit(registered_tools):
    result = invoke(
        registered_tools,
        "search_documentation",
        {"query": "docs/", "limit": 1},
    )

    assert len(result["results"]) == 1


@pytest.mark.parametrize(
    "query",
    ["", "   ", "x" * 501, "hello\x00world"],
)
def test_rejects_invalid_queries(registered_tools, query):
    with pytest.raises(ValueError):
        invoke(
            registered_tools,
            "search_documentation",
            {"query": query},
        )


@pytest.mark.parametrize("limit", [0, -1, 51, True, "5"])
def test_rejects_invalid_limits(registered_tools, limit):
    with pytest.raises(ValueError):
        invoke(
            registered_tools,
            "search_documentation",
            {"query": "test", "limit": limit},
        )


def test_model_cannot_choose_another_repository(registered_tools):
    with pytest.raises(TypeError):
        invoke(
            registered_tools,
            "search_documentation",
            {
                "query": "installation",
                "repository_id": "repo-b",
            },
        )


def test_index_check_failure_is_not_suppressed(
    registered_tools,
    monkeypatch,
):
    def fail_index_check(connection, repository):
        raise RuntimeError("index does not match repository")

    monkeypatch.setattr(
        search_tools,
        "_require_current_index",
        fail_index_check,
    )

    with pytest.raises(RuntimeError, match="index does not match"):
        invoke(
            registered_tools,
            "search_documentation",
            {"query": "installation"},
        )