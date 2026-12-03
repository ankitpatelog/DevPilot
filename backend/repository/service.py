from __future__ import annotations

import hashlib
import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4
from backend.repository.indexer import index_repository

from backend.config import get_settings
from backend.core.exceptions import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
)
from backend.database.connection import database_connection
from backend.repository.downloader import (
    RepositoryDownloadError,
    download_repository,
)
from backend.repository.file_filter import check_entry
from backend.repository.github_client import (
    GitHubAPIError,
    InvalidGitHubURLError,
    fetch_repository_metadata,
    parse_github_url,
)
from backend.repository.project_detector import detect_project
from backend.repository.scanner import (
    RepositoryScanError,
    scan_repository,
)


logger = logging.getLogger(__name__)


LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "jsx",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".html": "html",
    ".css": "css",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".sql": "sql",
    ".sh": "bash",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".cpp": "cpp",
}


def validate_github_url(url: str) -> tuple[str, str, str]:
    """
    Adapt the new GitHub client to the service's existing error handling.

    InvalidInputError is converted to an HTTP 400 by FastAPI.
    """
    try:
        repository = parse_github_url(url)
    except InvalidGitHubURLError as exc:
        raise InvalidInputError(str(exc)) from exc

    return (
        repository.owner,
        repository.name,
        repository.canonical_url,
    )


def create_repository(url: str) -> dict:
    """
    Validate the URL and create a pending repository record.

    The background route calls clone_repository() after returning the
    initial record.
    """
    _, name, canonical_url = validate_github_url(url)

    repository_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO repositories (
                id,
                name,
                url,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                repository_id,
                name,
                canonical_url,
                "pending",
                created_at,
            ),
        )

    return get_repository(repository_id)


def get_repository(repository_id: str) -> dict:
    """Return repository details and persisted project metadata."""
    with database_connection() as connection:
        row = connection.execute(
            """
            SELECT
                repositories.id,
                repositories.name,
                repositories.url,
                repositories.status,
                repositories.commit_sha,
                repositories.error,
                repository_project_metadata.metadata_json
            FROM repositories
            LEFT JOIN repository_project_metadata
                ON repository_project_metadata.repository_id =
                   repositories.id
            WHERE repositories.id = ?
            """,
            (repository_id,),
        ).fetchone()

    if row is None:
        raise NotFoundError("Repository not found.")

    result = dict(row)
    metadata_json = result.pop("metadata_json")

    if metadata_json:
        result["project_metadata"] = json.loads(metadata_json)
    else:
        # Existing repositories and pending clones may not have metadata.
        result["project_metadata"] = {}

    return result


def _update_repository_status(
    repository_id: str,
    *,
    status: str,
    error: str | None = None,
) -> None:
    """Update status without discarding an existing commit SHA."""
    with database_connection() as connection:
        connection.execute(
            """
            UPDATE repositories
            SET status = ?, error = ?
            WHERE id = ?
            """,
            (status, error, repository_id),
        )


def _repository_root(repository_id: str) -> Path:
    """
    Build the workspace path for a repository ID previously looked up in
    the database.

    IDs created by this application are UUIDs.
    """
    return (
        get_settings().workspace_dir
        / "repos"
        / repository_id
    )


def _save_ingestion_result(
    repository_id: str,
    *,
    repository_root: Path,
    commit_sha: str,
    project_metadata: dict,
    files: list[dict],
) -> None:
    """
    Save repository metadata and build the code index in one transaction.

    The repository becomes ready only after file records, project metadata,
    and the code index have been saved successfully.
    """
    settings = get_settings()

    with database_connection() as connection:
        connection.execute(
            """
            DELETE FROM repository_files
            WHERE repository_id = ?
            """,
            (repository_id,),
        )

        connection.executemany(
            """
            INSERT INTO repository_files (
                repository_id,
                path,
                extension,
                size_bytes,
                content_hash
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    repository_id,
                    file_record["path"],
                    file_record["extension"],
                    file_record["size_bytes"],
                    file_record["hash"],
                )
                for file_record in files
            ],
        )

        connection.execute(
            """
            INSERT INTO repository_project_metadata (
                repository_id,
                metadata_json
            )
            VALUES (?, ?)
            ON CONFLICT(repository_id)
            DO UPDATE SET metadata_json = excluded.metadata_json
            """,
            (
                repository_id,
                json.dumps(project_metadata),
            ),
        )

        index_result = index_repository(
            connection,
            repository_id=repository_id,
            repository_root=repository_root,
            commit_sha=commit_sha,
            scanned_files=files,
            max_file_size_bytes=settings.max_file_size_bytes,
        )

        connection.execute(
            """
            UPDATE repositories
            SET status = 'ready',
                commit_sha = ?,
                error = NULL
            WHERE id = ?
            """,
            (commit_sha, repository_id),
        )

    logger.info(
        "Code index built: repository_id=%s files=%s symbols=%s "
        "parse_errors=%s",
        repository_id,
        index_result.indexed_files,
        index_result.indexed_symbols,
        index_result.parse_errors,
    )

def clone_repository(repository_id: str) -> None:
    """
    Background ingestion pipeline.

    The existing API route already calls this function by name, so keeping
    the name preserves compatibility with the frontend and existing tests.

    Steps:
      1. Retrieve repository metadata from GitHub.
      2. Check GitHub's reported size.
      3. Clone the default branch.
      4. Scan accepted files.
      5. Detect project technologies.
      6. Persist results and mark the repository ready.
    """
    repository_record = get_repository(repository_id)
    settings = get_settings()

    _update_repository_status(
        repository_id,
        status="cloning",
    )

    downloaded_path: Path | None = None

    try:
        repository = parse_github_url(repository_record["url"])

        github_metadata = fetch_repository_metadata(
            repository,
            timeout_seconds=settings.http_timeout_seconds,
        )

        # GitHub's reported size is in KB and is only an estimate.
        if (
            github_metadata.size_kb
            > settings.max_repository_size_mb * 1024
        ):
            raise RepositoryDownloadError(
                "Repository exceeds the configured size limit."
            )

        download = download_repository(
            repository_id=repository_id,
            repository_url=repository.canonical_url,
            workspace_dir=settings.workspace_dir,
            timeout_seconds=settings.git_clone_timeout_seconds,
        )

        downloaded_path = download.local_path

        _update_repository_status(
            repository_id,
            status="processing",
        )

        scan = scan_repository(
            downloaded_path,
            max_file_size_bytes=settings.max_file_size_bytes,
        )

        project_metadata = detect_project(
            downloaded_path,
            max_file_size_bytes=settings.max_file_size_bytes,
        )

        # Use the scanner's accepted-file count as the persisted count.
        project_metadata["total_files"] = scan["total_files"]

        _save_ingestion_result(
            repository_id,
            repository_root=downloaded_path,
            commit_sha=download.commit_sha,
            project_metadata=project_metadata,
            files=scan["files"],
        )

        logger.info(
            "Repository ingestion completed: repository_id=%s files=%s",
            repository_id,
            scan["total_files"],
        )

    except Exception as exc:
        logger.exception(
            "Repository ingestion failed: repository_id=%s",
            repository_id,
        )

        # Only remove a directory if the downloader successfully returned it.
        # The downloader cleans up its own failed clone attempts.
        if downloaded_path is not None:
            shutil.rmtree(downloaded_path, ignore_errors=True)

        if isinstance(
            exc,
            (
                GitHubAPIError,
                InvalidGitHubURLError,
                RepositoryDownloadError,
                RepositoryScanError,
            ),
        ):
            message = str(exc)
        else:
            # Avoid leaking local paths or internal exception details to the UI.
            message = "Repository ingestion failed unexpectedly."

        _update_repository_status(
            repository_id,
            status="failed",
            error=message,
        )


def _resolve_safe_path(
    repository_id: str,
    relative_path: str,
) -> tuple[Path, Path]:
    """
    Resolve a repository-relative path and apply the shared file filter.

    The workspace is assumed to be controlled by this local application.
    This is not a race-resistant defense against another process modifying
    files concurrently.
    """
    repository = get_repository(repository_id)

    if repository["status"] != "ready":
        raise ConflictError("Repository is not ready for browsing.")

    root = _repository_root(repository_id)

    if root.is_symlink() or not root.is_dir():
        raise NotFoundError("Repository workspace not found.")

    root = root.resolve()

    if "\x00" in relative_path or "\\" in relative_path:
        raise InvalidInputError("Invalid repository path.")

    parsed_path = PurePosixPath(relative_path)

    if parsed_path.is_absolute() or ".." in parsed_path.parts:
        raise InvalidInputError("Path must stay inside the repository.")

    candidate = root.joinpath(*parsed_path.parts)

    filter_result = check_entry(
        root,
        candidate,
        max_file_size_bytes=get_settings().max_file_size_bytes,
    )

    if not filter_result.allowed:
        if filter_result.reason in {
            "unreadable_or_missing",
            "not_regular_file",
        }:
            raise NotFoundError("Repository path not found.")

        raise InvalidInputError(
            f"Repository path is not available: {filter_result.reason}."
        )

    return root, candidate


def get_tree(repository_id: str, relative_path: str = "") -> dict:
    """
    Return immediate accepted children of a directory.

    This preserves the existing Streamlit API contract.
    """
    root, directory = _resolve_safe_path(
        repository_id,
        relative_path,
    )

    if not directory.is_dir():
        raise NotFoundError("Directory not found.")

    settings = get_settings()
    entries: list[dict] = []

    try:
        children = list(directory.iterdir())
    except OSError as exc:
        raise InvalidInputError(
            "Directory could not be read."
        ) from exc

    for item in children:
        result = check_entry(
            root,
            item,
            max_file_size_bytes=settings.max_file_size_bytes,
        )

        if not result.allowed:
            continue

        if item.is_dir():
            entry_type = "directory"
        elif item.is_file():
            entry_type = "file"
        else:
            continue

        entries.append(
            {
                "name": item.name,
                "path": item.relative_to(root).as_posix(),
                "type": entry_type,
            }
        )

    entries.sort(
        key=lambda entry: (
            entry["type"] != "directory",
            entry["name"].lower(),
        )
    )

    return {
        "path": (
            ""
            if directory == root
            else directory.relative_to(root).as_posix()
        ),
        "entries": entries,
    }


def read_file(repository_id: str, relative_path: str) -> dict:
    """Read an accepted UTF-8 file without changing its line endings."""
    root, file_path = _resolve_safe_path(
        repository_id,
        relative_path,
    )

    if not file_path.is_file():
        raise NotFoundError("File not found.")

    settings = get_settings()
    suffix = file_path.suffix.lower()

    if settings.allowed_file_extensions:
        if suffix not in settings.allowed_file_extensions:
            raise InvalidInputError(
                "This file extension is not allowed."
            )

    try:
        with file_path.open("rb") as file:
            raw = file.read(settings.max_file_size_bytes + 1)
    except OSError as exc:
        raise InvalidInputError("File could not be read.") from exc

    if len(raw) > settings.max_file_size_bytes:
        raise InvalidInputError(
            "File exceeds the configured size limit."
        )

    if b"\x00" in raw:
        raise InvalidInputError("Binary files cannot be displayed.")

    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidInputError(
            "Only UTF-8 text files can be displayed."
        ) from exc

    return {
        "path": file_path.relative_to(root).as_posix(),
        "content": content,
        "language": LANGUAGE_BY_EXTENSION.get(suffix, "text"),
        "size_bytes": len(raw),
        "hash": hashlib.sha256(raw).hexdigest(),
    }