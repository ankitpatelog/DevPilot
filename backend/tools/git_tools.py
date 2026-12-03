"""
Narrow read-only Git inspection.

The registered tool reports HEAD from a trusted workspace path. It does not
report working-tree modifications and does not establish that the workspace
matches the indexed snapshot.

Repository identity, workspace path, and indexed commit must be supplied by
trusted orchestration, not by model-generated tool arguments.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Union

from backend.tools.registry import ToolRegistry


GIT_READ_AGENTS = frozenset(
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

_COMMIT_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")

DEFAULT_TIMEOUT_SECONDS = 10


class GitInspectionError(RuntimeError):
    """Git inspection could not be completed safely."""


def _validate_commit(value: str, *, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a commit hash string")

    normalized = value.strip().lower()

    if not _COMMIT_PATTERN.fullmatch(normalized):
        raise ValueError(
            f"{name} must be a full 40-character or 64-character "
            "hexadecimal commit hash"
        )

    return normalized


def _git_environment() -> Dict[str, str]:
    """
    Build a reduced environment for this Git invocation.

    Do not inherit arbitrary GIT_* variables, which could redirect Git to
    another repository or configuration.
    """
    environment: Dict[str, str] = {}

    # Git for Windows and temporary-file handling may need these variables.
    for name in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP"):
        value = os.environ.get(name)
        if value is not None:
            environment[name] = value

    environment.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "LC_ALL": "C",
        }
    )

    return environment


def _read_git_head(
    repository_root: Path,
    *,
    timeout_seconds: int,
) -> str:
    """
    Return the full HEAD commit hash.

    This deliberately runs only `git rev-parse --verify HEAD^{commit}`.
    It does not invoke repository scripts or request a working-tree scan.
    """
    if not repository_root.is_dir():
        raise GitInspectionError("repository workspace is not a directory")

    git_directory = repository_root / ".git"

    # This initial implementation accepts a regular .git directory only.
    # Git worktrees and repositories with a .git indirection file are not
    # supported here.
    if git_directory.is_symlink() or not git_directory.is_dir():
        raise GitInspectionError(
            "workspace must contain a non-symlink .git directory"
        )

    git_executable = shutil.which("git")
    if git_executable is None:
        raise GitInspectionError("Git executable was not found on PATH")

    command = [
        git_executable,
        "--no-optional-locks",
        "-c",
        "core.fsmonitor=false",
        "-c",
        f"core.hooksPath={os.devnull}",
        "--git-dir",
        str(git_directory),
        "--work-tree",
        str(repository_root),
        "rev-parse",
        "--verify",
        "HEAD^{commit}",
    ]

    try:
        completed = subprocess.run(
            command,
            cwd=str(repository_root),
            env=_git_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitInspectionError("Git inspection timed out") from exc
    except OSError as exc:
        raise GitInspectionError("Git could not be started") from exc

    if completed.returncode != 0:
        # Avoid returning repository-controlled Git error text to the model.
        raise GitInspectionError("Git could not resolve HEAD to a commit")

    try:
        output = completed.stdout.decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise GitInspectionError("Git returned an invalid HEAD value") from exc

    try:
        return _validate_commit(output, name="Git HEAD")
    except ValueError as exc:
        raise GitInspectionError("Git returned an invalid HEAD value") from exc


def register_git_tools(
    registry: ToolRegistry,
    *,
    repository_id: str,
    repository_root: Union[str, Path],
    indexed_commit: Optional[str],
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> None:
    """
    Register Git inspection for one trusted repository workspace.

    The caller is responsible for resolving and authorizing repository_root
    using the application's repository service before calling this function.
    """
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise ValueError("repository_id must be a non-empty string")

    if isinstance(timeout_seconds, bool) or not isinstance(
        timeout_seconds, int
    ):
        raise ValueError("timeout_seconds must be an integer")

    if timeout_seconds < 1 or timeout_seconds > 60:
        raise ValueError("timeout_seconds must be between 1 and 60")

    if not isinstance(repository_root, (str, Path)):
        raise ValueError("repository_root must be a path")

    root = Path(repository_root).resolve()
    bound_repository_id = repository_id.strip()

    normalized_indexed_commit: Optional[str] = None
    if indexed_commit is not None:
        normalized_indexed_commit = _validate_commit(
            indexed_commit,
            name="indexed_commit",
        )

    def get_git_head() -> Dict[str, Any]:
        live_head = _read_git_head(
            root,
            timeout_seconds=timeout_seconds,
        )

        matches_index: Optional[bool] = None
        if normalized_indexed_commit is not None:
            matches_index = live_head == normalized_indexed_commit

        return {
            "repository_id": bound_repository_id,
            "live_head": live_head,
            "indexed_commit": normalized_indexed_commit,
            "head_matches_indexed_commit": matches_index,
            "warnings": [
                (
                    "Matching commits do not prove the workspace is clean "
                    "or identical to the indexed snapshot."
                ),
                "Uncommitted and untracked changes are not inspected.",
            ],
        }

    registry.register(
        name="get_git_head",
        function=get_git_head,
        allowed_agents=GIT_READ_AGENTS,
    )