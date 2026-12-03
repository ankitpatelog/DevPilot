from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database.connection import database_connection
from backend.main import create_app
from backend.repository import service as repository_service


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspaces"))

    get_settings.cache_clear()

    def fake_clone(repository_id: str) -> None:
        root = (
            get_settings().workspace_dir
            / "repos"
            / repository_id
        )

        root.mkdir(parents=True)

        (root / "README.md").write_text(
            "# Sample repository\n",
            encoding="utf-8",
        )

        (root / ".env").write_text(
            "SECRET=do-not-display\n",
            encoding="utf-8",
        )

        source_dir = root / "src"
        source_dir.mkdir()

        (source_dir / "main.py").write_bytes(
    b"print('hello')\n",
)

        with database_connection() as connection:
            connection.execute(
                """
                UPDATE repositories
                SET status = 'ready', commit_sha = ?
                WHERE id = ?
                """,
                ("a" * 40, repository_id),
            )

    monkeypatch.setattr(
        repository_service,
        "clone_repository",
        fake_clone,
    )

    app = create_app()

    with TestClient(app) as test_client:
        yield test_client

    get_settings.cache_clear()


def connect_sample_repository(client: TestClient) -> str:
    response = client.post(
        "/repositories/connect",
        json={"url": "https://github.com/example/sample"},
    )

    assert response.status_code == 202

    return response.json()["id"]


def test_health(client: TestClient):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


def test_connect_and_read_repository(client: TestClient):
    repository_id = connect_sample_repository(client)

    response = client.get(f"/repositories/{repository_id}")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["commit_sha"] == "a" * 40


def test_invalid_repository_url(client: TestClient):
    response = client.post(
        "/repositories/connect",
        json={"url": "https://example.com/owner/repo"},
    )

    assert response.status_code == 400


def test_unknown_repository(client: TestClient):
    response = client.get("/repositories/does-not-exist")

    assert response.status_code == 404


def test_tree_and_file(client: TestClient):
    repository_id = connect_sample_repository(client)

    tree_response = client.get(
        f"/repositories/{repository_id}/tree",
        params={"path": ""},
    )

    assert tree_response.status_code == 200

    names = {
        entry["name"]
        for entry in tree_response.json()["entries"]
    }

    assert "README.md" in names
    assert "src" in names
    assert ".env" not in names

    file_response = client.get(
        f"/repositories/{repository_id}/file",
        params={"path": "src/main.py"},
    )

    assert file_response.status_code == 200
    assert file_response.json()["content"] == "print('hello')\n"
    assert file_response.json()["language"] == "python"


def test_path_traversal_is_rejected(client: TestClient):
    repository_id = connect_sample_repository(client)

    response = client.get(
        f"/repositories/{repository_id}/file",
        params={"path": "../test.db"},
    )

    assert response.status_code == 400


def test_excluded_file_is_rejected(client: TestClient):
    repository_id = connect_sample_repository(client)

    response = client.get(
        f"/repositories/{repository_id}/file",
        params={"path": ".env"},
    )

    assert response.status_code == 400


def test_task_and_incremental_events(client: TestClient):
    repository_id = connect_sample_repository(client)

    create_response = client.post(
        "/tasks",
        json={
            "repository_id": repository_id,
            "description": "Fix the example.",
            "task_type": "BUG_FIX",
            "target_files": ["src/main.py"],
        },
    )

    assert create_response.status_code == 202

    task_id = create_response.json()["id"]

    task_response = client.get(f"/tasks/{task_id}")

    assert task_response.status_code == 200
    assert task_response.json()["status"] == "unavailable"

    events_response = client.get(
        f"/tasks/{task_id}/events",
        params={"after": 0},
    )

    assert events_response.status_code == 200

    events = events_response.json()["events"]
    assert len(events) >= 2

    last_id = events[-1]["id"]

    next_response = client.get(
        f"/tasks/{task_id}/events",
        params={"after": last_id},
    )

    assert next_response.status_code == 200
    assert next_response.json()["events"] == []


def test_patch_endpoints_are_honest_stubs(client: TestClient):
    repository_id = connect_sample_repository(client)

    task_response = client.post(
        "/tasks",
        json={
            "repository_id": repository_id,
            "description": "Improve the example.",
            "task_type": "FILE_IMPROVEMENT",
            "target_files": [],
        },
    )

    task_id = task_response.json()["id"]

    diff_response = client.get(f"/tasks/{task_id}/diff")

    assert diff_response.status_code == 200
    assert diff_response.json()["files"] == []

    approve_response = client.post(f"/tasks/{task_id}/approve")
    reject_response = client.post(f"/tasks/{task_id}/reject")

    assert approve_response.status_code == 501
    assert reject_response.status_code == 501