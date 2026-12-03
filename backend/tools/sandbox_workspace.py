"""
Prepare a temporary workspace from indexed repository text.

This module does not execute repository code or start Docker.

The indexed snapshot may be incomplete and may not match the live workspace.
Only use repository IDs and database connections selected by trusted backend
code. Before calling this module, orchestration must verify that the index is
ready and corresponds to the intended ingestion commit.

The temporary directory is deleted when the context manager exits normally
or with an exception. Process termination or a machine crash can leave
temporary files behind; durable recovery is not implemented here.
"""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Iterator, Optional, Union


MAX_FILES = 10_000
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 50_000_000
MAX_PATH_LENGTH = 1000
MAX_SEGMENT_LENGTH = 200

_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


class SandboxWorkspaceError(RuntimeError):
    """An indexed snapshot could not be prepared safely."""


def _validate_indexed_path(path: str) -> str:
    """
    Validate a portable repository-relative path.

    The policy deliberately rejects some filenames that are valid on Unix,
    so the same snapshot can be prepared on Windows.
    """
    if not isinstance(path, str) or not path:
        raise SandboxWorkspaceError("indexed path must be a non-empty string")

    if len(path) > MAX_PATH_LENGTH:
        raise SandboxWorkspaceError("indexed path exceeds the length limit")

    if "\\" in path or ":" in path or _CONTROL_CHARACTERS.search(path):
        raise SandboxWorkspaceError("indexed path contains unsafe characters")

    if path.startswith("/"):
        raise SandboxWorkspaceError("indexed path must be relative")

    parts = path.split("/")

    if any(part in ("", ".", "..") for part in parts):
        raise SandboxWorkspaceError("indexed path is not normalized")

    if str(PurePosixPath(path)) != path:
        raise SandboxWorkspaceError("indexed path is not normalized")

    for part in parts:
        if len(part) > MAX_SEGMENT_LENGTH:
            raise SandboxWorkspaceError("indexed path segment is too long")

        if part.endswith((" ", ".")):
            raise SandboxWorkspaceError(
                "indexed path has a non-portable trailing character"
            )

        if any(character in part for character in '<>"|?*'):
            raise SandboxWorkspaceError(
                "indexed path contains a non-portable character"
            )

        # Windows reserves these names even when followed by an extension.
        base_name = part.split(".", 1)[0].upper()
        if base_name in _WINDOWS_RESERVED_NAMES:
            raise SandboxWorkspaceError("indexed path uses a reserved name")

        if part.casefold() == ".git":
            raise SandboxWorkspaceError(
                "indexed paths inside .git are not permitted"
            )

    return path


@contextmanager
def prepare_sandbox_workspace(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    temp_parent: Optional[Union[str, Path]] = None,
) -> Iterator[Path]:
    """
    Materialize indexed UTF-8 text into a fresh temporary directory.

    The caller must supply a connection that sees a consistent index snapshot.
    Do not concurrently replace the index on this connection while preparation
    is running. Index readiness and commit validation are caller
    responsibilities.

    Files are created exclusively and written as UTF-8 bytes, preserving
    indexed line endings. This does not recreate executable modes, symlinks,
    binary files, or Git metadata.
    """
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise ValueError("repository_id must be a non-empty string")

    if repository_id != repository_id.strip():
        raise ValueError("repository_id must not have surrounding whitespace")

    parent: Optional[Path] = None

    if temp_parent is not None:
        if not isinstance(temp_parent, (str, Path)):
            raise ValueError("temp_parent must be a path")

        parent = Path(temp_parent)

        if not parent.is_dir():
            raise ValueError("temp_parent must be an existing directory")

    # Do not put the untrusted repository ID in the temporary directory name.
    with tempfile.TemporaryDirectory(
        prefix="devpilot-sandbox-",
        dir=str(parent) if parent is not None else None,
    ) as temporary_directory:
        root = Path(temporary_directory)
        total_bytes = 0
        file_count = 0

        # Case-folding rejects collisions that would be ambiguous on Windows.
        # Track directory prefixes as well as complete file paths.
        file_keys = set()
        directory_keys = set()
        spelling_by_key = {}

        cursor = connection.execute(
            """
            SELECT
                path,
                length(CAST(content AS BLOB)) AS content_bytes,
                CASE
                    WHEN length(CAST(content AS BLOB)) <= ?
                    THEN content
                    ELSE NULL
                END AS bounded_content
            FROM code_index_fts
            WHERE repository_id = ?
            ORDER BY path
            LIMIT ?
            """,
            (MAX_FILE_BYTES, repository_id, MAX_FILES + 1),
        )

        for row in cursor:
            file_count += 1

            if file_count > MAX_FILES:
                raise SandboxWorkspaceError(
                    "indexed snapshot exceeds the file count limit"
                )

            path = _validate_indexed_path(row[0])
            content_bytes = row[1]
            content = row[2]

            if not isinstance(content_bytes, int) or not isinstance(content, str):
                raise SandboxWorkspaceError(
                    "indexed content is missing, invalid, or exceeds "
                    "the per-file size limit"
                )

            try:
                encoded = content.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise SandboxWorkspaceError(
                    "indexed content is not valid UTF-8 text"
                ) from exc

            # Check the actual bytes written, independently of SQLite's count.
            if len(encoded) > MAX_FILE_BYTES:
                raise SandboxWorkspaceError(
                    "indexed content exceeds the per-file size limit"
                )

            total_bytes += len(encoded)

            if total_bytes > MAX_TOTAL_BYTES:
                raise SandboxWorkspaceError(
                    "indexed snapshot exceeds the total size limit"
                )

            parts = path.split("/")
            prefixes = ["/".join(parts[:i]) for i in range(1, len(parts))]
            file_key = path.casefold()

            if file_key in file_keys or file_key in directory_keys:
                raise SandboxWorkspaceError(
                    "indexed paths contain a duplicate or file/directory collision"
                )

            for prefix in prefixes:
                key = prefix.casefold()

                if key in file_keys:
                    raise SandboxWorkspaceError(
                        "indexed paths contain a file/directory collision"
                    )

                previous = spelling_by_key.get(key)
                if previous is not None and previous != prefix:
                    raise SandboxWorkspaceError(
                        "indexed paths contain a case-insensitive collision"
                    )

                spelling_by_key[key] = prefix
                directory_keys.add(key)

            file_keys.add(file_key)

            destination = root.joinpath(*parts)

            try:
                destination.parent.mkdir(parents=True, exist_ok=True)

                # Exclusive creation avoids silently replacing an existing path.
                with destination.open("xb") as output:
                    output.write(encoded)
            except OSError as exc:
                raise SandboxWorkspaceError(
                    f"could not materialize indexed path: {path}"
                ) from exc

        if file_count == 0:
            raise SandboxWorkspaceError(
                "repository has no indexed files to prepare"
            )

        yield root