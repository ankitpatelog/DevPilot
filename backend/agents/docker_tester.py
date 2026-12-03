"""
Docker-backed tester for a validated single-file proposal.

The proposal is applied only to a temporary workspace created from the
indexed repository snapshot. The live repository is never modified here.

The container image and command must be supplied by trusted backend code,
not selected directly by an LLM or repository instructions.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence

from backend.agents.workflow import AgentState, TestResult
from backend.api.intelligence_routes import (
    _get_ready_repository,
    _require_current_index,
)
from backend.context.context_builder import _get_indexed_commit
from backend.database.connection import database_connection
from backend.tools.docker_runner import DockerRunnerError, run_in_docker
from backend.tools.execution_policy import ExecutionPolicy
from backend.tools.sandbox_workspace import (
    SandboxWorkspaceError,
    _validate_indexed_path,
    prepare_sandbox_workspace,
)


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _apply_to_temporary_workspace(
    workspace: Path,
    proposal: Dict[str, Any],
    *,
    repository_id: str,
) -> None:
    """
    Apply a proposal to a disposable workspace, never to the live repository.

    The workspace must have been freshly prepared by trusted backend code.
    The indexed base hash is checked before replacing or deleting a file.
    """
    if not isinstance(proposal, dict):
        raise ValueError("proposal must be an object")

    if proposal.get("repository_id") != repository_id:
        raise ValueError("proposal belongs to a different repository")

    operation = proposal.get("operation")
    if operation not in {"create", "replace", "delete"}:
        raise ValueError("unsupported proposal operation")

    path = _validate_indexed_path(proposal.get("path"))
    destination = workspace.joinpath(*path.split("/"))

    # Reject symlinks in existing path components. The temporary workspace
    # must not be writable by untrusted processes during preparation.
    current = workspace
    for part in path.split("/"):
        current = current / part
        if current.is_symlink():
            raise ValueError("proposal path contains a symlink")

    if operation == "create":
        if proposal.get("base_sha256") is not None:
            raise ValueError("create proposal must not have a base hash")

        if destination.exists():
            raise ValueError("create target already exists in workspace")

    else:
        if not destination.is_file():
            raise ValueError("proposal target is absent from workspace")

        base_hash = proposal.get("base_sha256")
        if not isinstance(base_hash, str):
            raise ValueError("proposal is missing its base hash")

        actual_hash = _sha256_bytes(destination.read_bytes())
        if actual_hash != base_hash:
            raise ValueError("workspace file does not match proposal base")

    if operation == "delete":
        if proposal.get("proposed_content") is not None:
            raise ValueError("delete proposal must not contain new content")

        destination.unlink()
        return

    content = proposal.get("proposed_content")
    expected_hash = proposal.get("proposed_sha256")

    if not isinstance(content, str) or not isinstance(expected_hash, str):
        raise ValueError("proposal is missing content or its hash")

    encoded = content.encode("utf-8")

    if _sha256_bytes(encoded) != expected_hash:
        raise ValueError("proposal content does not match its hash")

    destination.parent.mkdir(parents=True, exist_ok=True)

    if operation == "create":
        # Exclusive creation prevents silently replacing an existing file.
        with destination.open("xb") as output:
            output.write(encoded)
    else:
        destination.write_bytes(encoded)


def make_docker_tester(
    *,
    repository_id: str,
    commit_sha: str,
    policy: ExecutionPolicy,
    command: Sequence[str],
) -> Callable[[AgentState], TestResult]:
    """
    Create a tester bound to one repository, index commit and test command.

    The caller must select the image and command from trusted configuration.
    Do not pass a command suggested by the model directly to this function.
    """
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise ValueError("repository_id must be a non-empty string")

    if not isinstance(commit_sha, str) or not commit_sha.strip():
        raise ValueError("commit_sha must be a non-empty string")

    if not isinstance(policy, ExecutionPolicy):
        raise ValueError("policy must be an ExecutionPolicy")

    if (
        isinstance(command, (str, bytes))
        or not isinstance(command, (list, tuple))
        or not command
        or any(not isinstance(part, str) or not part for part in command)
    ):
        raise ValueError("command must be a non-empty list of strings")

    bound_repository_id = repository_id.strip()
    bound_commit = commit_sha.strip()
    bound_command = tuple(command)

    def tester(state: AgentState) -> TestResult:
        try:
            proposal = json.loads(state["proposal"])

            repository = _get_ready_repository(bound_repository_id)

            with database_connection() as connection:
                _require_current_index(connection, repository)

                indexed_commit = _get_indexed_commit(
                    connection,
                    bound_repository_id,
                )

                if indexed_commit != bound_commit:
                    return {
                        "status": "not_run",
                        "summary": (
                            "Tests were not run because the repository index "
                            "does not match the intended commit."
                        ),
                    }

                with prepare_sandbox_workspace(
                    connection,
                    repository_id=bound_repository_id,
                ) as workspace:
                    _apply_to_temporary_workspace(
                        workspace,
                        proposal,
                        repository_id=bound_repository_id,
                    )

                    result = run_in_docker(
                        workspace=workspace,
                        policy=policy,
                        command=bound_command,
                    )

            if not result.cleanup_succeeded:
                return {
                    "status": "not_run",
                    "summary": (
                        "Docker cleanup could not be confirmed. "
                        "The test result must not be treated as verified."
                    ),
                }

            if result.timed_out:
                return {
                    "status": "not_run",
                    "summary": "Docker test timed out before completion.",
                }

            if result.output_limit_exceeded:
                return {
                    "status": "not_run",
                    "summary": (
                        "Docker test exceeded the output limit; "
                        "its result is not verified."
                    ),
                }

            if result.exit_code is None or result.exit_code in (125, 126, 127):
                return {
                    "status": "not_run",
                    "summary": (
                        "Docker or the test command could not start "
                        "successfully.\n\n"
                        f"Output:\n{result.output}"
                    ),
                }

            status = "passed" if result.exit_code == 0 else "failed"

            return {
                "status": status,
                "summary": (
                    f"Docker test {status} with exit code "
                    f"{result.exit_code}.\n\n"
                    f"Output:\n{result.output}"
                ),
            }

        except (
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
            OSError,
            DockerRunnerError,
            SandboxWorkspaceError,
        ):
            # Avoid exposing potentially sensitive exception details or
            # repository paths to the LLM. Backend logging can be added when
            # this is connected to task handling.
            return {
                "status": "not_run",
                "summary": (
                    "Tests could not be run because workspace preparation, "
                    "proposal validation, or Docker execution failed."
                ),
            }

    return tester