"""
Minimal Docker runner for an already-prepared sandbox workspace.

This module runs repository commands inside Docker, not on the host.

Important:
- Docker and its daemon must be configured appropriately on the host.
- Docker is not a perfect security boundary against container escape.
- The workspace must be a disposable copy prepared by trusted backend code.
- The container image and command must be selected by trusted orchestration.
- Container cleanup after a backend or machine crash is not implemented here.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Union

from backend.tools.execution_policy import ExecutionPolicy


class DockerRunnerError(RuntimeError):
    """The sandbox runner could not start or manage Docker."""


@dataclass(frozen=True)
class DockerRunResult:
    """
    Result of one Docker run.

    `exit_code` is the Docker CLI exit code. It normally reflects the
    container command's exit code, but Docker itself can also fail.

    `cleanup_succeeded` means Docker reported successful removal, or that
    the named container did not exist during cleanup. It is not a durable
    crash-recovery guarantee.
    """

    exit_code: Optional[int]
    output: str
    timed_out: bool
    output_limit_exceeded: bool
    cleanup_succeeded: bool

    @property
    def succeeded(self) -> bool:
        return (
            self.exit_code == 0
            and not self.timed_out
            and not self.output_limit_exceeded
            and self.cleanup_succeeded
        )


def _validate_command(command: Sequence[str]) -> List[str]:
    if isinstance(command, (str, bytes)) or not isinstance(
        command, (list, tuple)
    ):
        raise ValueError("command must be a list or tuple of strings")

    if not command:
        raise ValueError("command must not be empty")

    if len(command) > 100:
        raise ValueError("command contains too many arguments")

    validated = []

    for argument in command:
        if not isinstance(argument, str):
            raise ValueError("every command argument must be a string")

        if "\x00" in argument:
            raise ValueError("command arguments must not contain null bytes")

        if len(argument) > 10_000:
            raise ValueError("command argument is too long")

        validated.append(argument)

    if not validated[0].strip():
        raise ValueError("command executable must not be empty")

    return validated


def _build_docker_command(
    *,
    docker_executable: str,
    container_name: str,
    workspace: Path,
    policy: ExecutionPolicy,
    command: Sequence[str],
) -> List[str]:
    """
    Build the Docker CLI arguments.

    The image entrypoint is overridden so that starting the container does not
    implicitly execute an image-defined entrypoint.
    """
    return [
        docker_executable,
        "run",
        "--name",
        container_name,
        "--pull",
        "never",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "65534:65534",
        "--pids-limit",
        str(policy.pids_limit),
        "--memory",
        f"{policy.memory_mb}m",
        "--memory-swap",
        f"{policy.memory_mb}m",
        "--cpus",
        str(policy.cpus),
        "--tmpfs",
        (
            f"/tmp:rw,noexec,nosuid,nodev,"
            f"size={policy.tmpfs_mb}m"
        ),
        "--mount",
        f"type=bind,source={workspace},target=/workspace,readonly",
        "--workdir",
        "/workspace",
        "--env",
        "HOME=/tmp",
        "--env",
        "TMPDIR=/tmp",
        "--log-driver",
        "none",
        "--entrypoint",
        command[0],
        policy.image,
        *command[1:],
    ]


def _remove_container(
    docker_executable: str,
    container_name: str,
) -> bool:
    """
    Attempt to remove a container by its unique name.

    A failed remove is considered successful only if a subsequent inspection
    confirms that Docker cannot find the container. If Docker itself is
    unavailable, cleanup is reported as failed.
    """
    try:
        removed = subprocess.run(
            [docker_executable, "rm", "--force", container_name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )

        if removed.returncode == 0:
            return True

        inspected = subprocess.run(
            [docker_executable, "inspect", "--type", "container", container_name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=15,
            check=False,
        )

        if inspected.returncode == 0:
            return False

        # Docker's standard "no such object" message indicates that the
        # named container does not exist. Other errors are not treated as
        # successful cleanup.
        error = inspected.stderr.decode("utf-8", errors="replace").lower()
        return "no such object" in error or "no such container" in error

    except (OSError, subprocess.TimeoutExpired):
        return False


def run_in_docker(
    *,
    workspace: Union[str, Path],
    policy: ExecutionPolicy,
    command: Sequence[str],
) -> DockerRunResult:
    """
    Run one command inside a restricted Docker container.

    `workspace` must be a disposable directory created by trusted backend
    code. It is mounted read-only. Tests that require writing inside the
    project directory may fail; they should use /tmp where possible.

    The process output is retained up to policy.max_output_bytes. If the
    limit is exceeded, the container is stopped and the result records that
    condition.
    """
    if not isinstance(policy, ExecutionPolicy):
        raise ValueError("policy must be an ExecutionPolicy")

    validated_command = _validate_command(command)

    if not isinstance(workspace, (str, Path)):
        raise ValueError("workspace must be a path")

    workspace_path = Path(workspace).resolve()

    if not workspace_path.is_dir():
        raise ValueError("workspace must be an existing directory")

    # Docker --mount uses commas to separate mount parameters.
    if "," in str(workspace_path):
        raise ValueError("workspace path must not contain a comma")

    docker_executable = shutil.which("docker")

    if docker_executable is None:
        raise DockerRunnerError("Docker executable was not found on PATH")

    container_name = f"devpilot-sandbox-{uuid.uuid4().hex}"

    docker_command = _build_docker_command(
        docker_executable=docker_executable,
        container_name=container_name,
        workspace=workspace_path,
        policy=policy,
        command=validated_command,
    )

    output_buffer = bytearray()
    output_limit_reached = threading.Event()
    reader_finished = threading.Event()

    process: Optional[subprocess.Popen] = None
    reader_thread: Optional[threading.Thread] = None

    timed_out = False
    cleanup_succeeded = False
    exit_code: Optional[int] = None

    def read_output() -> None:
        assert process is not None
        assert process.stdout is not None

        try:
            while True:
                chunk = process.stdout.read(8192)

                if not chunk:
                    break

                remaining = policy.max_output_bytes - len(output_buffer)

                if remaining > 0:
                    output_buffer.extend(chunk[:remaining])

                if len(chunk) > remaining:
                    output_limit_reached.set()
                    break
        finally:
            reader_finished.set()

    try:
        try:
            process = subprocess.Popen(
                docker_command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                shell=False,
            )
        except OSError as exc:
            raise DockerRunnerError("Docker could not be started") from exc

        reader_thread = threading.Thread(
            target=read_output,
            name=f"{container_name}-output",
            daemon=True,
        )
        reader_thread.start()

        try:
            exit_code = process.wait(timeout=policy.timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True

        # The reader can detect excessive output before the timeout, but
        # process.wait() above does not monitor that event. Cleanup below
        # still stops the container after the bounded timeout.
    finally:
        cleanup_succeeded = _remove_container(
            docker_executable,
            container_name,
        )

        if process is not None and process.poll() is None:
            process.kill()

        if process is not None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

        if reader_thread is not None:
            reader_thread.join(timeout=5)

        if process is not None and process.stdout is not None:
            process.stdout.close()

    if not reader_finished.is_set():
        raise DockerRunnerError(
            "Docker output reader did not finish; cleanup may need inspection"
        )

    return DockerRunResult(
        exit_code=exit_code,
        output=bytes(output_buffer).decode("utf-8", errors="replace"),
        timed_out=timed_out,
        output_limit_exceeded=output_limit_reached.is_set(),
        cleanup_succeeded=cleanup_succeeded,
    )