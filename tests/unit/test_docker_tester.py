import hashlib
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from backend.agents import docker_tester
from backend.agents.docker_tester import make_docker_tester
from backend.tools.execution_policy import ExecutionPolicy


IMAGE = "python@sha256:" + ("a" * 64)


def sha256(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def make_proposal(
    *,
    operation="replace",
    path="app.py",
    base="old\n",
    content="new\n",
    repository_id="repo-a",
):
    return {
        "repository_id": repository_id,
        "operation": operation,
        "path": path,
        "base_sha256": sha256(base) if base is not None else None,
        "proposed_content": content,
        "proposed_sha256": sha256(content) if content is not None else None,
    }


@pytest.fixture
def environment(monkeypatch, tmp_path):
    calls = {
        "docker": [],
        "workspace": None,
    }

    @contextmanager
    def fake_database_connection():
        yield object()

    @contextmanager
    def fake_workspace(connection, *, repository_id):
        workspace = tmp_path / "temporary-workspace"
        workspace.mkdir()
        (workspace / "app.py").write_bytes(b"old\n")
        calls["workspace"] = workspace
        yield workspace

    monkeypatch.setattr(
        docker_tester,
        "database_connection",
        fake_database_connection,
    )
    monkeypatch.setattr(
        docker_tester,
        "_get_ready_repository",
        lambda repository_id: {"id": repository_id},
    )
    monkeypatch.setattr(
        docker_tester,
        "_require_current_index",
        lambda connection, repository: None,
    )
    monkeypatch.setattr(
        docker_tester,
        "_get_indexed_commit",
        lambda connection, repository_id: "commit-a",
    )
    monkeypatch.setattr(
        docker_tester,
        "prepare_sandbox_workspace",
        fake_workspace,
    )

    def fake_run(*, workspace, policy, command):
        calls["docker"].append(
            {
                "workspace": workspace,
                "command": command,
                "content": (workspace / "app.py").read_bytes(),
            }
        )

        return SimpleNamespace(
            exit_code=0,
            output="1 test passed",
            timed_out=False,
            output_limit_exceeded=False,
            cleanup_succeeded=True,
        )

    monkeypatch.setattr(docker_tester, "run_in_docker", fake_run)

    return calls


def make_tester():
    return make_docker_tester(
        repository_id="repo-a",
        commit_sha="commit-a",
        policy=ExecutionPolicy(image=IMAGE),
        command=["python", "-B", "-m", "pytest", "-p", "no:cacheprovider"],
    )


def test_runs_proposal_in_temporary_workspace(environment):
    tester = make_tester()

    result = tester({"proposal": json.dumps(make_proposal())})

    assert result["status"] == "passed"
    assert "1 test passed" in result["summary"]
    assert environment["docker"][0]["content"] == b"new\n"
    assert environment["docker"][0]["command"] == (
        "python",
        "-B",
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
    )


def test_base_hash_mismatch_does_not_run_docker(environment):
    proposal = make_proposal(base="different\n")

    result = make_tester()({"proposal": json.dumps(proposal)})

    assert result["status"] == "not_run"
    assert environment["docker"] == []


def test_other_repository_proposal_is_rejected(environment):
    proposal = make_proposal(repository_id="repo-b")

    result = make_tester()({"proposal": json.dumps(proposal)})

    assert result["status"] == "not_run"
    assert environment["docker"] == []


def test_unsafe_path_is_rejected(environment):
    proposal = make_proposal(path="../outside.py")

    result = make_tester()({"proposal": json.dumps(proposal)})

    assert result["status"] == "not_run"
    assert environment["docker"] == []


def test_content_hash_mismatch_is_rejected(environment):
    proposal = make_proposal()
    proposal["proposed_content"] = "changed after proposal"

    result = make_tester()({"proposal": json.dumps(proposal)})

    assert result["status"] == "not_run"
    assert environment["docker"] == []


def test_index_commit_mismatch_does_not_run_docker(environment, monkeypatch):
    monkeypatch.setattr(
        docker_tester,
        "_get_indexed_commit",
        lambda connection, repository_id: "different-commit",
    )

    result = make_tester()({"proposal": json.dumps(make_proposal())})

    assert result["status"] == "not_run"
    assert "index" in result["summary"]
    assert environment["docker"] == []


@pytest.mark.parametrize(
    ("exit_code", "expected_status"),
    [
        (0, "passed"),
        (1, "failed"),
        (125, "not_run"),
        (126, "not_run"),
        (127, "not_run"),
        (None, "not_run"),
    ],
)
def test_maps_docker_exit_codes(
    environment,
    monkeypatch,
    exit_code,
    expected_status,
):
    monkeypatch.setattr(
        docker_tester,
        "run_in_docker",
        lambda **kwargs: SimpleNamespace(
            exit_code=exit_code,
            output="test output",
            timed_out=False,
            output_limit_exceeded=False,
            cleanup_succeeded=True,
        ),
    )

    result = make_tester()({"proposal": json.dumps(make_proposal())})

    assert result["status"] == expected_status


@pytest.mark.parametrize(
    "overrides",
    [
        {"timed_out": True},
        {"output_limit_exceeded": True},
        {"cleanup_succeeded": False},
    ],
)
def test_incomplete_run_is_not_reported_as_passed(
    environment,
    monkeypatch,
    overrides,
):
    values = {
        "exit_code": 0,
        "output": "",
        "timed_out": False,
        "output_limit_exceeded": False,
        "cleanup_succeeded": True,
    }
    values.update(overrides)

    monkeypatch.setattr(
        docker_tester,
        "run_in_docker",
        lambda **kwargs: SimpleNamespace(**values),
    )

    result = make_tester()({"proposal": json.dumps(make_proposal())})

    assert result["status"] == "not_run"


def test_invalid_json_returns_not_run(environment):
    result = make_tester()({"proposal": "not JSON"})

    assert result["status"] == "not_run"
    assert environment["docker"] == []


def test_rejects_string_command():
    with pytest.raises(ValueError, match="command"):
        make_docker_tester(
            repository_id="repo-a",
            commit_sha="commit-a",
            policy=ExecutionPolicy(image=IMAGE),
            command="python -m pytest",
        )
        