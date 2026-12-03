from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.repository.downloader import (
    RepositoryDownloadError,
    download_repository,
)


def test_download_returns_path_and_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repository_id = str(uuid4())
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))

        if "clone" in command:
            # Simulate Git creating the target directory.
            Path(command[-1]).mkdir(parents=True)
            return SimpleNamespace(stdout="")

        if "rev-parse" in command:
            return SimpleNamespace(stdout=("a" * 40) + "\n")

        raise AssertionError(f"Unexpected command: {command}")

    monkeypatch.setattr(
        "backend.repository.downloader.subprocess.run",
        fake_run,
    )

    result = download_repository(
        repository_id=repository_id,
        repository_url="https://github.com/example/project",
        workspace_dir=tmp_path,
        timeout_seconds=60,
    )

    assert result.repository_id == repository_id
    assert result.repository_url == "https://github.com/example/project"
    assert result.local_path == tmp_path / "repos" / repository_id
    assert result.commit_sha == "a" * 40

    clone_command, clone_options = calls[0]

    assert "--depth" in clone_command
    assert "--no-recurse-submodules" in clone_command
    assert clone_options["timeout"] == 60
    assert clone_options["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_invalid_repository_id_is_rejected(tmp_path: Path):
    with pytest.raises(RepositoryDownloadError, match="UUID"):
        download_repository(
            repository_id="../outside",
            repository_url="https://github.com/example/project",
            workspace_dir=tmp_path,
        )


def test_existing_workspace_is_not_overwritten(tmp_path: Path):
    repository_id = str(uuid4())
    destination = tmp_path / "repos" / repository_id
    destination.mkdir(parents=True)

    marker = destination / "keep.txt"
    marker.write_text("keep", encoding="utf-8")

    with pytest.raises(
        RepositoryDownloadError,
        match="already exists",
    ):
        download_repository(
            repository_id=repository_id,
            repository_url="https://github.com/example/project",
            workspace_dir=tmp_path,
        )

    assert marker.read_text(encoding="utf-8") == "keep"


def test_failed_clone_removes_partial_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    import subprocess

    repository_id = str(uuid4())
    destination = tmp_path / "repos" / repository_id

    def fake_run(command, **kwargs):
        destination.mkdir(parents=True)
        raise subprocess.CalledProcessError(
            returncode=1,
            cmd=command,
        )

    monkeypatch.setattr(
        "backend.repository.downloader.subprocess.run",
        fake_run,
    )

    with pytest.raises(
        RepositoryDownloadError,
        match="could not clone",
    ):
        download_repository(
            repository_id=repository_id,
            repository_url="https://github.com/example/project",
            workspace_dir=tmp_path,
        )

    assert not destination.exists()


def test_timeout_removes_partial_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    import subprocess

    repository_id = str(uuid4())
    destination = tmp_path / "repos" / repository_id

    def fake_run(command, **kwargs):
        destination.mkdir(parents=True)
        raise subprocess.TimeoutExpired(
            cmd=command,
            timeout=kwargs["timeout"],
        )

    monkeypatch.setattr(
        "backend.repository.downloader.subprocess.run",
        fake_run,
    )

    with pytest.raises(RepositoryDownloadError, match="timed out"):
        download_repository(
            repository_id=repository_id,
            repository_url="https://github.com/example/project",
            workspace_dir=tmp_path,
            timeout_seconds=1,
        )

    assert not destination.exists()


def test_invalid_commit_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repository_id = str(uuid4())
    destination = tmp_path / "repos" / repository_id

    def fake_run(command, **kwargs):
        if "clone" in command:
            destination.mkdir(parents=True)
            return SimpleNamespace(stdout="")

        return SimpleNamespace(stdout="not-a-valid-sha\n")

    monkeypatch.setattr(
        "backend.repository.downloader.subprocess.run",
        fake_run,
    )

    with pytest.raises(
        RepositoryDownloadError,
        match="invalid commit SHA",
    ):
        download_repository(
            repository_id=repository_id,
            repository_url="https://github.com/example/project",
            workspace_dir=tmp_path,
        )

    assert not destination.exists()