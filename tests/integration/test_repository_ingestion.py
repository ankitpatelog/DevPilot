from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database.connection import database_connection
from backend.main import create_app
from backend.repository.downloader import DownloadResult
from backend.repository.github_client import (
    GitHubAPIError,
    GitHubRepositoryMetadata,
)
from backend.repository import service as repository_service


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspaces"))

    get_settings.cache_clear()

    def fake_metadata(repository, *, timeout_seconds):
        return GitHubRepositoryMetadata(
            owner=repository.owner,
            name=repository.name,
            canonical_url=repository.canonical_url,
            default_branch="main",
            size_kb=100,
            description="Test repository",
        )

    def fake_download(
        *,
        repository_id,
        repository_url,
        workspace_dir,
        timeout_seconds,
    ):
        root = Path(workspace_dir) / "repos" / repository_id
        root.mkdir(parents=True)

        (root / "requirements.txt").write_bytes(
            b"fastapi>=0.115\npytest>=8\n"
        )

        source = root / "backend"
        source.mkdir()

        (source / "main.py").write_bytes(
            b"print('hello')\n"
        )

        (root / ".env").write_bytes(
            b"SECRET=do-not-display\n"
        )

        return DownloadResult(
            repository_id=repository_id,
            repository_url=repository_url,
            local_path=root,
            commit_sha="a" * 40,
        )

    monkeypatch.setattr(
        repository_service,
        "fetch_repository_metadata",
        fake_metadata,
    )
    monkeypatch.setattr(
        repository_service,
        "download_repository",
        fake_download,
    )

    with TestClient(create_app()) as test_client:
        yield test_client

    get_settings.cache_clear()


def test_ingestion_persists_metadata_and_files(client: TestClient):
    response = client.post(
        "/repositories/connect",
        json={"url": "https://github.com/example/project"},
    )

    assert response.status_code == 202

    repository_id = response.json()["id"]

    # TestClient waits for FastAPI BackgroundTasks to finish before the
    # request returns. In a real server the initial response is sent first.
    details_response = client.get(
        f"/repositories/{repository_id}"
    )

    assert details_response.status_code == 200

    details = details_response.json()

    assert details["status"] == "ready"
    assert details["commit_sha"] == "a" * 40

    metadata = details["project_metadata"]

    assert metadata["languages"] == ["Python"]
    assert metadata["frameworks"] == ["FastAPI"]
    assert metadata["test_frameworks"] == ["pytest"]
    assert metadata["total_files"] == 2

    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT path, size_bytes, content_hash
            FROM repository_files
            WHERE repository_id = ?
            ORDER BY path
            """,
            (repository_id,),
        ).fetchall()

    assert [row["path"] for row in rows] == [
        "backend/main.py",
        "requirements.txt",
    ]

    assert all(row["size_bytes"] > 0 for row in rows)
    assert all(len(row["content_hash"]) == 64 for row in rows)

    tree_response = client.get(
        f"/repositories/{repository_id}/tree",
        params={"path": ""},
    )

    assert tree_response.status_code == 200

    names = {
        entry["name"]
        for entry in tree_response.json()["entries"]
    }

    assert "backend" in names
    assert "requirements.txt" in names
    assert ".env" not in names


def test_metadata_failure_marks_repository_failed(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    def fail_metadata(repository, *, timeout_seconds):
        raise GitHubAPIError("GitHub metadata request failed.")

    monkeypatch.setattr(
        repository_service,
        "fetch_repository_metadata",
        fail_metadata,
    )

    response = client.post(
        "/repositories/connect",
        json={"url": "https://github.com/example/project"},
    )

    repository_id = response.json()["id"]

    details = client.get(
        f"/repositories/{repository_id}"
    ).json()

    assert details["status"] == "failed"
    assert details["error"] == "GitHub metadata request failed."