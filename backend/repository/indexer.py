from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from backend.repository.file_filter import check_entry
from backend.repository.parser import parse_source
from backend.repository.symbol_extractor import Symbol, extract_symbols


class RepositoryIndexError(Exception):
    """The repository index could not be created or queried."""


@dataclass(frozen=True)
class IndexResult:
    """Summary of one successful index operation."""

    repository_id: str
    commit_sha: str
    indexed_files: int
    indexed_symbols: int
    parse_errors: int


def initialize_index(connection: sqlite3.Connection) -> None:
    """
    Create the index tables if they do not already exist.

    The caller owns the connection and transaction. FTS5 must be enabled
    in the SQLite library used by Python.
    """
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS code_index_files (
                repository_id TEXT NOT NULL,
                path TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                PRIMARY KEY (repository_id, path)
            )
            """
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS code_index_symbols (
                repository_id TEXT NOT NULL,
                file_path TEXT NOT NULL,
                language TEXT NOT NULL,
                name TEXT NOT NULL,
                qualified_name TEXT NOT NULL,
                symbol_type TEXT NOT NULL,
                line INTEGER NOT NULL,
                end_line INTEGER NOT NULL,
                class_name TEXT,
                is_async INTEGER,
                PRIMARY KEY (
                    repository_id,
                    file_path,
                    symbol_type,
                    qualified_name,
                    line
                )
            )
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_code_symbols_repo_name
            ON code_index_symbols(repository_id, name)
            """
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS code_index_runs (
                repository_id TEXT PRIMARY KEY,
                commit_sha TEXT NOT NULL,
                indexed_files INTEGER NOT NULL,
                indexed_symbols INTEGER NOT NULL,
                parse_errors INTEGER NOT NULL
            )
            """
        )

        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS code_index_fts
            USING fts5(
                repository_id UNINDEXED,
                path UNINDEXED,
                content,
                tokenize = 'unicode61'
            )
            """
        )

    except sqlite3.OperationalError as exc:
        raise RepositoryIndexError(
            "Could not initialize the code index. "
            "Check that SQLite FTS5 is available."
        ) from exc


def _safe_file_path(root: Path, relative_path: str) -> Path:
    """Validate a scanner-provided repository-relative path."""
    if not relative_path or "\x00" in relative_path or "\\" in relative_path:
        raise RepositoryIndexError("Invalid indexed file path.")

    path = PurePosixPath(relative_path)

    if path.is_absolute() or ".." in path.parts:
        raise RepositoryIndexError(
            f"Indexed path escapes the repository: {relative_path}"
        )

    return root.joinpath(*path.parts)


def _read_verified_file(
    root: Path,
    record: dict[str, Any],
    max_file_size_bytes: int,
) -> tuple[str, str, str]:
    """
    Read one filtered file and verify its scanner-provided SHA-256 hash.

    Fail rather than indexing content that differs from the scan.
    """
    relative_path = record.get("path")
    expected_hash = record.get("hash")

    if not isinstance(relative_path, str):
        raise RepositoryIndexError("File record has an invalid path.")

    if not isinstance(expected_hash, str):
        raise RepositoryIndexError(
            f"File record has no valid hash: {relative_path}"
        )

    file_path = _safe_file_path(root, relative_path)

    decision = check_entry(
        root,
        file_path,
        max_file_size_bytes=max_file_size_bytes,
    )

    if not decision.allowed or not file_path.is_file():
        raise RepositoryIndexError(
            f"File is no longer available for indexing: {relative_path}"
        )

    try:
        with file_path.open("rb") as file:
            raw = file.read(max_file_size_bytes + 1)
    except OSError as exc:
        raise RepositoryIndexError(
            f"Could not read file for indexing: {relative_path}"
        ) from exc

    if len(raw) > max_file_size_bytes:
        raise RepositoryIndexError(
            f"File exceeds the size limit: {relative_path}"
        )

    actual_hash = hashlib.sha256(raw).hexdigest()

    if actual_hash != expected_hash:
        raise RepositoryIndexError(
            f"File changed after scanning: {relative_path}"
        )

    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RepositoryIndexError(
            f"File is not UTF-8: {relative_path}"
        ) from exc

    return relative_path, actual_hash, content


def index_repository(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    repository_root: Path,
    commit_sha: str,
    scanned_files: list[dict[str, Any]],
    max_file_size_bytes: int = 1_048_576,
) -> IndexResult:
    """
    Replace the code and symbol index for one repository.

    `scanned_files` must be the `files` list returned by scan_repository().

    The caller owns the connection. A savepoint ensures that this operation
    rolls back its changes on failure, including when the caller already has
    an open transaction.

    The commit SHA is recorded as the index's declared base revision.
    This function verifies scanned file hashes, but does not independently
    verify Git HEAD or prove that the working tree matches that commit.
    """
    if not repository_id.strip():
        raise ValueError("repository_id cannot be empty.")

    if not commit_sha.strip():
        raise ValueError("commit_sha cannot be empty.")

    if max_file_size_bytes <= 0:
        raise ValueError("max_file_size_bytes must be greater than zero.")

    root = Path(repository_root)

    if root.is_symlink() or not root.is_dir():
        raise RepositoryIndexError(
            "Repository root must be an existing non-symlink directory."
        )

    root = root.resolve()

    connection.execute("SAVEPOINT repository_index")

    try:
        initialize_index(connection)

        connection.execute(
            "DELETE FROM code_index_fts WHERE repository_id = ?",
            (repository_id,),
        )
        connection.execute(
            "DELETE FROM code_index_symbols WHERE repository_id = ?",
            (repository_id,),
        )
        connection.execute(
            "DELETE FROM code_index_files WHERE repository_id = ?",
            (repository_id,),
        )

        indexed_files = 0
        indexed_symbols = 0
        parse_errors = 0

        for record in scanned_files:
            if not isinstance(record, dict):
                raise RepositoryIndexError("Invalid scanner file record.")

            path, content_hash, content = _read_verified_file(
                root,
                record,
                max_file_size_bytes,
            )

            connection.execute(
                """
                INSERT INTO code_index_files (
                    repository_id, path, content_hash
                )
                VALUES (?, ?, ?)
                """,
                (repository_id, path, content_hash),
            )

            connection.execute(
                """
                INSERT INTO code_index_fts (
                    repository_id, path, content
                )
                VALUES (?, ?, ?)
                """,
                (repository_id, path, content),
            )

            parsed = parse_source(path, content)

            if parsed["status"] in {"error", "partial"}:
                parse_errors += 1

            symbols: list[Symbol] = extract_symbols(parsed)

            for symbol in symbols:
                connection.execute(
                    """
                    INSERT INTO code_index_symbols (
                        repository_id,
                        file_path,
                        language,
                        name,
                        qualified_name,
                        symbol_type,
                        line,
                        end_line,
                        class_name,
                        is_async
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        repository_id,
                        symbol.file_path,
                        symbol.language,
                        symbol.name,
                        symbol.qualified_name,
                        symbol.symbol_type,
                        symbol.line,
                        symbol.end_line,
                        symbol.class_name,
                        (
                            None
                            if symbol.is_async is None
                            else int(symbol.is_async)
                        ),
                    ),
                )

            indexed_files += 1
            indexed_symbols += len(symbols)

        connection.execute(
            """
            INSERT INTO code_index_runs (
                repository_id,
                commit_sha,
                indexed_files,
                indexed_symbols,
                parse_errors
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(repository_id)
            DO UPDATE SET
                commit_sha = excluded.commit_sha,
                indexed_files = excluded.indexed_files,
                indexed_symbols = excluded.indexed_symbols,
                parse_errors = excluded.parse_errors
            """,
            (
                repository_id,
                commit_sha,
                indexed_files,
                indexed_symbols,
                parse_errors,
            ),
        )

        connection.execute("RELEASE SAVEPOINT repository_index")

    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT repository_index")
        connection.execute("RELEASE SAVEPOINT repository_index")
        raise

    return IndexResult(
        repository_id=repository_id,
        commit_sha=commit_sha,
        indexed_files=indexed_files,
        indexed_symbols=indexed_symbols,
        parse_errors=parse_errors,
    )


def search_code(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    query: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """
    Search indexed file content using FTS5.

    Words are combined with AND. This function accepts ordinary text, not
    raw FTS query syntax. Results are ranked by SQLite's BM25 score;
    lower scores rank first.
    """
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100.")

    # Construct a safe FTS expression from words instead of accepting raw
    # FTS operators or passing user syntax directly to MATCH.
    terms = re.findall(r"\w+", query, flags=re.UNICODE)

    if not terms:
        return []

    if len(terms) > 20:
        raise ValueError("Search query cannot exceed 20 terms.")

    expression = " AND ".join(f'"{term}"' for term in terms)

    rows = connection.execute(
        """
        SELECT path, bm25(code_index_fts) AS score
        FROM code_index_fts
        WHERE code_index_fts MATCH ?
          AND repository_id = ?
        ORDER BY score ASC, path ASC
        LIMIT ?
        """,
        (expression, repository_id, limit),
    ).fetchall()

    return [
        {"path": row[0], "score": row[1]}
        for row in rows
    ]


def search_symbols(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    query: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """
    Search symbol names by literal substring.

    Exact name matches rank before substring matches. Percent and underscore
    in the query are treated literally, not as SQL LIKE wildcards.
    """
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100.")

    value = query.strip()

    if not value:
        return []

    escaped = (
        value.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )

    rows = connection.execute(
        """
        SELECT
            file_path,
            language,
            name,
            qualified_name,
            symbol_type,
            line,
            end_line,
            class_name,
            is_async
        FROM code_index_symbols
        WHERE repository_id = ?
          AND (
              name LIKE ? ESCAPE '\\'
              OR qualified_name LIKE ? ESCAPE '\\'
          )
        ORDER BY
            CASE WHEN name = ? COLLATE NOCASE THEN 0 ELSE 1 END,
            name COLLATE NOCASE,
            file_path,
            line
        LIMIT ?
        """,
        (
            repository_id,
            f"%{escaped}%",
            f"%{escaped}%",
            value,
            limit,
        ),
    ).fetchall()

    return [
        {
            "file_path": row[0],
            "language": row[1],
            "name": row[2],
            "qualified_name": row[3],
            "symbol_type": row[4],
            "line": row[5],
            "end_line": row[6],
            "class_name": row[7],
            "is_async": None if row[8] is None else bool(row[8]),
        }
        for row in rows
    ]