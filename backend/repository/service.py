import hashlib
import logging
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from uuid import uuid4

import requests

from backend.config import get_settings
from backend.core.exceptions import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
)
from backend.database.connection import database_connection


logger = logging.getLogger(__name__)

GITHUB_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")

EXCLUDED_NAMES = {
    ".git",
    ".env",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    ".next",
}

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
    Accept only canonical HTTPS GitHub repository URLs.

    Examples:
        https://github.com/owner/repository
        https://github.com/owner/repository.git
    """
    parsed = urlsplit(url.strip())

    if (
        parsed.scheme != "https"
        or parsed.hostname != "github.com"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
        or parsed.query
        or parsed.fragment
    ):
        raise InvalidInputError(
            "Use an HTTPS GitHub repository URL such as "
            "https://github.com/owner/repository."
        )

    parts = parsed.path.strip("/").split("/")

    if len(parts) != 2:
        raise InvalidInputError(
            "The GitHub URL must contain exactly an owner and repository."
        )

    owner, repository = parts

    if repository.endswith(".git"):
        repository = repository[:-4]

    if (
        not owner
        or not repository
        or owner in {".", ".."}
        or repository in {".", ".."}
        or not GITHUB_NAME_PATTERN.fullmatch(owner)
        or not GITHUB_NAME_PATTERN.fullmatch(repository)
    ):
        raise InvalidInputError("Invalid GitHub owner or repository name.")

    canonical_url = f"https://github.com/{owner}/{repository}"

    return owner, repository, canonical_url


def create_repository(url: str) -> dict:
    owner, name, canonical_url = validate_github_url(url)

    repository_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO repositories (
                id, name, url, status, created_at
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
    with database_connection() as connection:
        row = connection.execute(
            """
            SELECT id, name, url, status, commit_sha, error
            FROM repositories
            WHERE id = ?
            """,
            (repository_id,),
        ).fetchone()

    if row is None:
        raise NotFoundError("Repository not found.")

    result = dict(row)

    # Project detection is added in Subsystem 3.
    result["project_metadata"] = {
        "languages": [],
        "frameworks": [],
        "test_frameworks": [],
        "total_files": None,
    }

    return result


def _update_repository(
    repository_id: str,
    *,
    status: str,
    commit_sha: str | None = None,
    error: str | None = None,
) -> None:
    with database_connection() as connection:
        connection.execute(
            """
            UPDATE repositories
            SET status = ?, commit_sha = ?, error = ?
            WHERE id = ?
            """,
            (status, commit_sha, error, repository_id),
        )


def _repository_root(repository_id: str) -> Path:
    """
    Repository IDs come from SQLite and are generated UUIDs.

    A database lookup must happen before this path is used.
    """
    return get_settings().workspace_dir / "repos" / repository_id


def clone_repository(repository_id: str) -> None:
    """
    Background operation: verify public GitHub metadata, shallow clone,
    and record the checked-out commit.

    The metadata size check is an estimate, not a hard disk quota.
    """
    repository = get_repository(repository_id)
    owner, name, canonical_url = validate_github_url(repository["url"])
    settings = get_settings()
    target = _repository_root(repository_id)

    _update_repository(repository_id, status="cloning")

    try:
        metadata_response = requests.get(
            f"https://api.github.com/repos/{owner}/{name}",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "multi-agent-ai-engineer",
            },
            timeout=settings.http_timeout_seconds,
            allow_redirects=False,
        )

        if metadata_response.status_code != 200:
            raise RuntimeError(
                "Could not access the repository through the GitHub API. "
                "Check that it is public and that GitHub rate limits "
                "have not been exceeded."
            )

        metadata = metadata_response.json()

        if metadata.get("private") is not False:
            raise RuntimeError("Only public repositories are supported.")

        size_kb = metadata.get("size")

        if not isinstance(size_kb, int) or size_kb < 0:
            raise RuntimeError("GitHub did not provide a valid repository size.")

        if size_kb > settings.max_repository_size_mb * 1024:
            raise RuntimeError("Repository exceeds the configured size limit.")

        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists():
            raise RuntimeError("Repository workspace already exists.")

        # Prevent interactive credential prompts and inherited Git configuration.
        git_env = os.environ.copy()
        git_env.update(
            {
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_LFS_SKIP_SMUDGE": "1",
            }
        )

        subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=" + os.devnull,
                "-c",
                "protocol.file.allow=never",
                "clone",
                "--depth",
                "1",
                "--no-recurse-submodules",
                "--",
                canonical_url + ".git",
                str(target),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=settings.git_clone_timeout_seconds,
            env=git_env,
        )

        result = subprocess.run(
            [
                "git",
                "-C",
                str(target),
                "rev-parse",
                "HEAD",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
            env=git_env,
        )

        commit_sha = result.stdout.strip()

        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", commit_sha):
            raise RuntimeError("Git returned an invalid commit SHA.")

        _update_repository(
            repository_id,
            status="ready",
            commit_sha=commit_sha,
        )

    except Exception as exc:
        logger.exception("Repository clone failed: repository_id=%s", repository_id)

        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

        if isinstance(exc, subprocess.TimeoutExpired):
            message = "Repository clone timed out."
        elif isinstance(exc, FileNotFoundError):
            message = "Git is not installed or is not available on PATH."
        elif isinstance(exc, requests.RequestException):
            message = "Could not reach the GitHub API."
        elif isinstance(exc, subprocess.CalledProcessError):
            message = "Git could not clone the repository."
        else:
            message = str(exc)

        _update_repository(
            repository_id,
            status="failed",
            error=message,
        )


def _is_excluded_name(name: str) -> bool:
    lowered = name.lower()

    return (
        lowered in EXCLUDED_NAMES
        or lowered.startswith(".env.")
    )


def _resolve_safe_path(
    repository_id: str,
    relative_path: str,
) -> tuple[Path, Path]:
    """
    Resolve an existing repository path and reject traversal and symlinks.

    The repository is assumed to be modified only by this application.
    Stronger race-resistant filesystem isolation is a later hardening step.
    """
    repository = get_repository(repository_id)

    if repository["status"] != "ready":
        raise ConflictError("Repository is not ready for browsing.")

    root = _repository_root(repository_id).resolve()

    if not root.is_dir():
        raise NotFoundError("Repository workspace not found.")

    if "\x00" in relative_path or "\\" in relative_path:
        raise InvalidInputError("Invalid repository path.")

    parsed_path = PurePosixPath(relative_path)

    if parsed_path.is_absolute() or ".." in parsed_path.parts:
        raise InvalidInputError("Path must stay inside the repository.")

    current = root

    for part in parsed_path.parts:
        if part in {"", "."}:
            continue

        if _is_excluded_name(part):
            raise InvalidInputError("This path is excluded.")

        current = current / part

        if current.is_symlink():
            raise InvalidInputError("Symbolic links are not supported.")

    resolved = current.resolve()

    if not resolved.is_relative_to(root):
        raise InvalidInputError("Path must stay inside the repository.")

    return root, resolved


def get_tree(repository_id: str, relative_path: str = "") -> dict:
    root, directory = _resolve_safe_path(repository_id, relative_path)

    if not directory.is_dir():
        raise NotFoundError("Directory not found.")

    entries: list[dict] = []

    for item in directory.iterdir():
        if _is_excluded_name(item.name) or item.is_symlink():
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
        "path": "" if directory == root else directory.relative_to(root).as_posix(),
        "entries": entries,
    }


def read_file(repository_id: str, relative_path: str) -> dict:
    root, file_path = _resolve_safe_path(repository_id, relative_path)

    if not file_path.is_file():
        raise NotFoundError("File not found.")

    settings = get_settings()
    suffix = file_path.suffix.lower()

    if settings.allowed_file_extensions:
        if suffix not in settings.allowed_file_extensions:
            raise InvalidInputError("This file extension is not allowed.")

    if file_path.stat().st_size > settings.max_file_size_bytes:
        raise InvalidInputError("File exceeds the configured size limit.")

    with file_path.open("rb") as file:
        raw = file.read(settings.max_file_size_bytes + 1)

    if len(raw) > settings.max_file_size_bytes:
        raise InvalidInputError("File exceeds the configured size limit.")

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