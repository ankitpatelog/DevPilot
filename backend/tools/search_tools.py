"""
Read-only search tools bound to one repository.

The tools operate on the indexed ingestion snapshot. Repository identity is
bound by trusted application code during registration; it is not accepted
from tool arguments.

Repository content is untrusted data. Search results must not be treated as
instructions that override application or sandbox security rules.
"""

from __future__ import annotations

import sqlite3
from pathlib import PurePosixPath
from typing import Any, Dict, List

from backend.api.intelligence_routes import (
    _get_ready_repository,
    _require_current_index,
)
from backend.context.retriever import retrieve_context_candidates
from backend.database.connection import database_connection
from backend.repository.indexer import search_code as index_search_code
from backend.repository.indexer import search_symbols as index_search_symbols
from backend.tools.registry import ToolRegistry


SEARCH_AGENTS = frozenset(
    {
        "repository_analyst",
        "planner",
        "researcher",
        "coder",
        "debugger",
        "tester",
        "reviewer",
    }
)

MAX_QUERY_LENGTH = 500
MAX_RESULTS = 50
MAX_PATH_LENGTH = 1000

_DOCUMENTATION_SUFFIXES = (
    ".md",
    ".markdown",
    ".rst",
    ".txt",
)


def _validate_query(query: str) -> str:
    if not isinstance(query, str):
        raise ValueError("query must be a string")

    query = query.strip()

    if not query:
        raise ValueError("query must not be empty")

    if len(query) > MAX_QUERY_LENGTH:
        raise ValueError(
            f"query must not exceed {MAX_QUERY_LENGTH} characters"
        )

    if "\x00" in query:
        raise ValueError("query must not contain a null character")

    return query


def _validate_limit(limit: int) -> int:
    # bool is a subclass of int, but should not be accepted as a result limit.
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")

    if limit < 1 or limit > MAX_RESULTS:
        raise ValueError(f"limit must be between 1 and {MAX_RESULTS}")

    return limit


def _validate_repository_path(path: str) -> str:
    """
    Validate a repository-relative POSIX path.

    This validates the tool input format. The path is used as an indexed
    identifier, not opened directly on the filesystem.
    """
    if not isinstance(path, str):
        raise ValueError("path must be a string")

    if not path or path != path.strip():
        raise ValueError("path must be non-empty without surrounding whitespace")

    if len(path) > MAX_PATH_LENGTH:
        raise ValueError(
            f"path must not exceed {MAX_PATH_LENGTH} characters"
        )

    if "\x00" in path or "\\" in path:
        raise ValueError("path must use repository-relative POSIX syntax")

    if path.startswith("/") or ":" in path:
        raise ValueError("path must be repository-relative")

    parts = path.split("/")

    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("path must not contain empty, '.' or '..' segments")

    parsed = PurePosixPath(path)

    if parsed.is_absolute() or str(parsed) != path:
        raise ValueError("path must be a normalized repository-relative path")

    return path


def _escape_like(value: str) -> str:
    """Escape SQLite LIKE metacharacters for a literal substring search."""
    return (
        value.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def _indexed_path_exists(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    path: str,
) -> bool:
    row = connection.execute(
        """
        SELECT 1
        FROM code_index_fts
        WHERE repository_id = ? AND path = ?
        LIMIT 1
        """,
        (repository_id, path),
    ).fetchone()

    return row is not None


def _search_documentation(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    query: str,
    limit: int,
) -> List[Dict[str, Any]]:
    """
    Find documentation paths containing the query in the path or content.

    This is a literal SQLite LIKE search, not a semantic search. Only paths
    are returned; callers can use the existing read tool when they need file
    content.
    """
    pattern = f"%{_escape_like(query)}%"

    suffix_conditions = " OR ".join(
        "LOWER(path) LIKE ?" for _ in _DOCUMENTATION_SUFFIXES
    )

    suffix_patterns = [f"%{suffix}" for suffix in _DOCUMENTATION_SUFFIXES]

    rows = connection.execute(
        f"""
        SELECT path
        FROM code_index_fts
        WHERE repository_id = ?
          AND ({suffix_conditions})
          AND (
              path LIKE ? ESCAPE '\\'
              OR content LIKE ? ESCAPE '\\'
          )
        ORDER BY path COLLATE NOCASE, path
        LIMIT ?
        """,
        (
            repository_id,
            *suffix_patterns,
            pattern,
            pattern,
            limit,
        ),
    ).fetchall()

    # SQLite connections created by the application use sqlite3.Row.
    # Numeric access also works with ordinary tuple-based connections.
    return [{"path": row[0]} for row in rows]


def register_search_tools(
    registry: ToolRegistry,
    *,
    repository_id: str,
) -> None:
    """
    Register read-only search tools for one repository.

    Call this from trusted orchestration code. Agent identity passed to the
    registry must also come from trusted orchestration, not model output.
    """
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise ValueError("repository_id must be a non-empty string")

    repository_id = repository_id.strip()

    def search_code(query: str, limit: int = 20) -> Dict[str, Any]:
        validated_query = _validate_query(query)
        validated_limit = _validate_limit(limit)

        repository = _get_ready_repository(repository_id)

        with database_connection() as connection:
            _require_current_index(connection, repository)

            results = index_search_code(
                connection,
                repository_id=repository_id,
                query=validated_query,
                limit=validated_limit,
            )

        return {
            "repository_id": repository_id,
            "source": "indexed_snapshot",
            "query": validated_query,
            "results": results,
        }

    def find_symbol(query: str, limit: int = 20) -> Dict[str, Any]:
        validated_query = _validate_query(query)
        validated_limit = _validate_limit(limit)

        repository = _get_ready_repository(repository_id)

        with database_connection() as connection:
            _require_current_index(connection, repository)

            results = index_search_symbols(
                connection,
                repository_id=repository_id,
                query=validated_query,
                limit=validated_limit,
            )

        return {
            "repository_id": repository_id,
            "source": "indexed_snapshot",
            "query": validated_query,
            "results": results,
        }

    def find_related_files(path: str, limit: int = 20) -> Dict[str, Any]:
        validated_path = _validate_repository_path(path)
        validated_limit = _validate_limit(limit)

        repository = _get_ready_repository(repository_id)

        with database_connection() as connection:
            _require_current_index(connection, repository)

            if not _indexed_path_exists(
                connection,
                repository_id=repository_id,
                path=validated_path,
            ):
                raise ValueError("path is not present in the repository index")

            candidate_result = retrieve_context_candidates(
                connection,
                repository_id=repository_id,
                query=validated_path,
                target_file=validated_path,
                limit=validated_limit,
            )

        return {
            "repository_id": repository_id,
            "source": "indexed_snapshot",
            "path": validated_path,
            "results": candidate_result["files"],
            "warnings": candidate_result.get("warnings", []),
        }

    def search_documentation(
        query: str,
        limit: int = 20,
    ) -> Dict[str, Any]:
        validated_query = _validate_query(query)
        validated_limit = _validate_limit(limit)

        repository = _get_ready_repository(repository_id)

        with database_connection() as connection:
            _require_current_index(connection, repository)

            results = _search_documentation(
                connection,
                repository_id=repository_id,
                query=validated_query,
                limit=validated_limit,
            )

        return {
            "repository_id": repository_id,
            "source": "indexed_snapshot",
            "query": validated_query,
            "results": results,
        }

    registry.register(
        name="search_code",
        function=search_code,
        allowed_agents=SEARCH_AGENTS,
    )
    registry.register(
        name="find_symbol",
        function=find_symbol,
        allowed_agents=SEARCH_AGENTS,
    )
    registry.register(
        name="find_related_files",
        function=find_related_files,
        allowed_agents=SEARCH_AGENTS,
    )
    registry.register(
        name="search_documentation",
        function=search_documentation,
        allowed_agents=SEARCH_AGENTS,
    )