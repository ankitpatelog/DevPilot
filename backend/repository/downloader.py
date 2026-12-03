from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from backend.repository.github_client import parse_github_url


class RepositoryDownloadError(Exception):
    """A repository could not be downloaded safely."""


@dataclass(frozen=True)
class DownloadResult:
    """Information about a successfully downloaded repository."""

    repository_id: str
    repository_url: str
    local_path: Path
    commit_sha: str


def _validate_repository_id(repository_id: str) -> str:
    """
    Validate the repository ID before using it as a folder name.

    IDs created by the current backend are UUID strings.
    """
    try:
        parsed = UUID(repository_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise RepositoryDownloadError(
            "Repository ID must be a valid UUID."
        ) from exc

    return str(parsed)


def _git_environment() -> dict[str, str]:
    """
    Build a controlled environment for Git.

    This prevents interactive prompts and avoids loading the user's global
    Git configuration. It also prevents Git LFS from downloading large
    objects automatically if Git LFS is installed.
    """
    environment = os.environ.copy()

    # Avoid inherited Git repository/configuration overrides.
    for key in list(environment):
        if key.startswith("GIT_"):
            environment.pop(key)

    environment.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_LFS_SKIP_SMUDGE": "1",
        }
    )

    return environment


def download_repository(
    *,
    repository_id: str,
    repository_url: str,
    workspace_dir: Path,
    timeout_seconds: int = 120,
) -> DownloadResult:
    """
    Clone a public GitHub repository and record its checked-out commit.

    The target folder is:

        <workspace_dir>/repos/<repository_id>

    The clone uses the repository's default branch at the time of cloning.
    The returned commit SHA identifies the snapshot that was downloaded.

    This function does not perform GitHub metadata or repository size
    checks. The calling service must perform those checks first.
    """
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be greater than zero.")

    safe_id = _validate_repository_id(repository_id)
    repository = parse_github_url(repository_url)

    repos_dir = Path(workspace_dir).expanduser().resolve() / "repos"
    destination = repos_dir / safe_id

    repos_dir.mkdir(parents=True, exist_ok=True)

    # Never overwrite or reuse a directory implicitly. The service layer
    # will implement reuse after checking persisted metadata.
    if destination.exists() or destination.is_symlink():
        raise RepositoryDownloadError(
            "The repository workspace already exists."
        )

    git_env = _git_environment()

    clone_command = [
        "git",
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "protocol.file.allow=never",
        "clone",
        "--depth",
        "1",
        "--no-recurse-submodules",
        "--",
        f"{repository.canonical_url}.git",
        str(destination),
    ]

    try:
        subprocess.run(
            clone_command,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=git_env,
        )

        result = subprocess.run(
            [
                "git",
                "-C",
                str(destination),
                "rev-parse",
                "--verify",
                "HEAD",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=min(timeout_seconds, 30),
            env=git_env,
        )

        commit_sha = result.stdout.strip().lower()

        # Git repositories can use SHA-1 or SHA-256 object IDs.
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit_sha):
            raise RepositoryDownloadError(
                "Git returned an invalid commit SHA."
            )

        return DownloadResult(
            repository_id=safe_id,
            repository_url=repository.canonical_url,
            local_path=destination,
            commit_sha=commit_sha,
        )

    except subprocess.TimeoutExpired as exc:
        _remove_failed_clone(destination)
        raise RepositoryDownloadError(
            "Repository download timed out."
        ) from exc

    except FileNotFoundError as exc:
        _remove_failed_clone(destination)
        raise RepositoryDownloadError(
            "Git was not found. Install Git and make sure it is on PATH."
        ) from exc

    except subprocess.CalledProcessError as exc:
        _remove_failed_clone(destination)
        raise RepositoryDownloadError(
            "Git could not clone or inspect the repository."
        ) from exc

    except RepositoryDownloadError:
        _remove_failed_clone(destination)
        raise


def _remove_failed_clone(destination: Path) -> None:
    """Remove an incomplete clone created by this operation."""
    if destination.is_dir() and not destination.is_symlink():
        shutil.rmtree(destination, ignore_errors=True)