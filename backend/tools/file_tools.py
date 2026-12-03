"""
In-memory file change proposals.

This module does not modify the repository or persist proposals.

The repository ID is bound by trusted application code when the tool is
registered. Tool arguments cannot select a different repository.

IMPORTANT:
- Indexed content is an ingestion snapshot, not necessarily the current
  workspace state.
- A proposed create may collide with an unindexed or newly created file.
- Proposals require separate validation, sandbox testing, review, and
  explicit approval before any future application.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import PurePosixPath
from typing import Any, Dict, Optional

from backend.api.intelligence_routes import (
    _get_ready_repository,
    _require_current_index,
)
from backend.database.connection import database_connection
from backend.tools.registry import ToolRegistry


PROPOSAL_AGENTS = frozenset({"coder"})

MAX_PATH_LENGTH = 1000
MAX_CONTENT_BYTES = 1_000_000
MAX_REASON_LENGTH = 2000

VALID_OPERATIONS = frozenset({"create", "replace", "delete"})


def _validate_path(path: str) -> str:
    """
    Validate a normalized repository-relative POSIX path.

    This is not a complete filesystem safety check. Future application code
    must independently check symlinks, path containment, platform-specific
    filenames, file policy, and race conditions.
    """
    if not isinstance(path, str):
        raise ValueError("path must be a string")

    if not path or path != path.strip():
        raise ValueError(
            "path must be non-empty and have no surrounding whitespace"
        )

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
        raise ValueError(
            "path must not contain empty, '.' or '..' segments"
        )

    parsed = PurePosixPath(path)

    if parsed.is_absolute() or str(parsed) != path:
        raise ValueError(
            "path must be a normalized repository-relative path"
        )

    # Do not propose changes inside Git's internal metadata directory.
    if any(part.casefold() == ".git" for part in parts):
        raise ValueError("changes inside .git are not allowed")

    return path


def _validate_content(content: Optional[str]) -> str:
    if not isinstance(content, str):
        raise ValueError(
            "content must be a string for create and replace operations"
        )

    if "\x00" in content:
        raise ValueError("content must not contain a null character")

    try:
        encoded = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("content must be valid UTF-8 text") from exc

    if len(encoded) > MAX_CONTENT_BYTES:
        raise ValueError(
            f"content must not exceed {MAX_CONTENT_BYTES} UTF-8 bytes"
        )

    return content


def _validate_reason(reason: str) -> str:
    if not isinstance(reason, str):
        raise ValueError("reason must be a string")

    reason = reason.strip()

    if not reason:
        raise ValueError("reason must not be empty")

    if len(reason) > MAX_REASON_LENGTH:
        raise ValueError(
            f"reason must not exceed {MAX_REASON_LENGTH} characters"
        )

    if "\x00" in reason:
        raise ValueError("reason must not contain a null character")

    return reason


def _sha256_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _read_indexed_content(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    path: str,
) -> Optional[str]:
    """
    Return indexed text for an exact repository/path pair.

    None means the path was not found in the index. An empty file is returned
    as an empty string and is distinct from a missing file.
    """
    rows = connection.execute(
        """
        SELECT content
        FROM code_index_fts
        WHERE repository_id = ? AND path = ?
        LIMIT 2
        """,
        (repository_id, path),
    ).fetchall()

    if not rows:
        return None

    if len(rows) != 1:
        raise RuntimeError(
            "repository index contains duplicate entries for the path"
        )

    content = rows[0][0]

    if not isinstance(content, str):
        raise RuntimeError("indexed file content is not text")

    try:
        encoded = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise RuntimeError("indexed content is not valid UTF-8") from exc

    if len(encoded) > MAX_CONTENT_BYTES:
        raise ValueError(
            "indexed base content exceeds the proposal size limit"
        )

    return content


def register_file_tools(
    registry: ToolRegistry,
    *,
    repository_id: str,
) -> None:
    """
    Register the in-memory proposal tool for one repository.

    Trusted orchestration must supply both repository identity and agent
    identity. Neither should be trusted when supplied by model output.
    """
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise ValueError("repository_id must be a non-empty string")

    repository_id = repository_id.strip()

    def propose_file_change(
        operation: str,
        path: str,
        reason: str,
        content: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not isinstance(operation, str) or operation not in VALID_OPERATIONS:
            raise ValueError(
                "operation must be one of: create, replace, delete"
            )

        validated_path = _validate_path(path)
        validated_reason = _validate_reason(reason)

        if operation in {"create", "replace"}:
            proposed_content: Optional[str] = _validate_content(content)
        else:
            if content is not None:
                raise ValueError(
                    "content must be omitted for a delete operation"
                )
            proposed_content = None

        repository = _get_ready_repository(repository_id)

        with database_connection() as connection:
            _require_current_index(connection, repository)

            base_content = _read_indexed_content(
                connection,
                repository_id=repository_id,
                path=validated_path,
            )

        if operation == "create" and base_content is not None:
            raise ValueError("path already exists in the repository index")

        if operation in {"replace", "delete"} and base_content is None:
            raise ValueError("path is not present in the repository index")

        if operation == "replace" and proposed_content == base_content:
            raise ValueError("replacement content is identical to the base")

        return {
            "repository_id": repository_id,
            "status": "proposed",
            "operation": operation,
            "path": validated_path,
            "reason": validated_reason,
            "base_source": "indexed_snapshot",
            "base_content": base_content,
            "base_sha256": (
                _sha256_text(base_content)
                if base_content is not None
                else None
            ),
            "proposed_content": proposed_content,
            "proposed_sha256": (
                _sha256_text(proposed_content)
                if proposed_content is not None
                else None
            ),
            "warnings": [
                "This proposal has not modified or validated the workspace.",
                (
                    "The index may differ from the current workspace; "
                    "future application must check the live file."
                ),
                (
                    "A create operation can collide with a file that is "
                    "not present in the index."
                ),
            ],
        }

    registry.register(
        name="propose_file_change",
        function=propose_file_change,
        allowed_agents=PROPOSAL_AGENTS,
    )