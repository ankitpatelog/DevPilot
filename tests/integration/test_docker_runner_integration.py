"""
Opt-in integration tests for the Docker sandbox runner.

Set DEVPILOT_TEST_IMAGE to a locally available Python image pinned by digest
before running. These tests create temporary containers and do not access the
network from inside those containers.
"""

import os
import shutil

import pytest

from backend.tools.docker_runner import run_in_docker
from backend.tools.execution_policy import ExecutionPolicy


IMAGE = os.environ.get("DEVPILOT_TEST_IMAGE")

pytestmark = pytest.mark.skipif(
    not IMAGE or shutil.which("docker") is None,
    reason=(
        "Set DEVPILOT_TEST_IMAGE to a local digest-pinned Python image "
        "and install Docker to run these tests"
    ),
)


def make_policy(timeout_seconds=20):
    return ExecutionPolicy(
        image=IMAGE,
        timeout_seconds=timeout_seconds,
        memory_mb=512,
        cpus=1,
        pids_limit=128,
        tmpfs_mb=128,
        max_output_bytes=16_384,
    )


def test_runs_python_and_reads_workspace(tmp_path):
    (tmp_path / "example.txt").write_bytes(b"hello from workspace\n")

    result = run_in_docker(
        workspace=tmp_path,
        policy=make_policy(),
        command=[
            "python",
            "-B",
            "-c",
            (
                "from pathlib import Path; "
                "print(Path('/workspace/example.txt').read_text().strip())"
            ),
        ],
    )

    assert result.succeeded, (
        f"exit_code={result.exit_code}, "
        f"cleanup_succeeded={result.cleanup_succeeded}, "
        f"output={result.output!r}"
    )
    assert "hello from workspace" in result.output


def test_container_runs_as_non_root(tmp_path):
    result = run_in_docker(
        workspace=tmp_path,
        policy=make_policy(),
        command=[
            "python",
            "-B",
            "-c",
            "import os; print('uid=' + str(os.getuid()))",
        ],
    )

    assert result.succeeded, result.output
    assert "uid=65534" in result.output


def test_workspace_and_root_filesystem_are_read_only(tmp_path):
    script = """
from pathlib import Path

for path in (Path('/workspace/should-not-exist'), Path('/should-not-exist')):
    try:
        path.write_text('unexpected')
    except OSError:
        print('blocked:', path)
    else:
        raise SystemExit('write unexpectedly succeeded: ' + str(path))
"""

    result = run_in_docker(
        workspace=tmp_path,
        policy=make_policy(),
        command=["python", "-B", "-c", script],
    )

    assert result.succeeded, result.output
    assert "blocked: /workspace/should-not-exist" in result.output
    assert "blocked: /should-not-exist" in result.output
    assert not (tmp_path / "should-not-exist").exists()


def test_no_docker_socket_is_mounted(tmp_path):
    result = run_in_docker(
        workspace=tmp_path,
        policy=make_policy(),
        command=[
            "python",
            "-B",
            "-c",
            (
                "from pathlib import Path; "
                "print('socket_exists=' + "
                "str(Path('/var/run/docker.sock').exists()))"
            ),
        ],
    )

    assert result.succeeded, result.output
    assert "socket_exists=False" in result.output


def test_timeout_is_reported_and_container_cleanup_succeeds(tmp_path):
    result = run_in_docker(
        workspace=tmp_path,
        policy=make_policy(timeout_seconds=3),
        command=["python", "-B", "-c", "import time; time.sleep(30)"],
    )

    assert result.timed_out is True
    assert result.succeeded is False
    assert result.cleanup_succeeded is True