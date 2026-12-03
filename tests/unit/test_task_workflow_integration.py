import json
import sqlite3
from contextlib import contextmanager

import pytest

from backend.api import patch_routes
from backend.tasks import service


@pytest.fixture
def database(monkeypatch, tmp_path):
    db_path = tmp_path / "tasks.db"

    @contextmanager
    def connection():
        db = sqlite3.connect(str(db_path))
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")

        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    with connection() as db:
        db.executescript(
            """
            CREATE TABLE repositories (
                id TEXT PRIMARY KEY
            );

            CREATE TABLE engineering_tasks (
                id TEXT PRIMARY KEY,
                repository_id TEXT NOT NULL,
                description TEXT NOT NULL,
                task_type TEXT NOT NULL,
                target_files_json TEXT NOT NULL,
                status TEXT NOT NULL,
                current_agent TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (repository_id) REFERENCES repositories(id)
            );
            """
        )

        db.execute(
            "INSERT INTO repositories (id) VALUES (?)",
            ("repo-1",),
        )

        db.execute(
            """
            INSERT INTO engineering_tasks (
                id,
                repository_id,
                description,
                task_type,
                target_files_json,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "task-1",
                "repo-1",
                "Update app.py",
                "BUG_FIX",
                json.dumps(["app.py"]),
                "pending",
                "2025-01-01T00:00:00+00:00",
            ),
        )

    monkeypatch.setattr(service, "database_connection", connection)
    monkeypatch.setattr(patch_routes, "database_connection", connection)
    monkeypatch.setattr(service, "emit_event", lambda **kwargs: None)

    return connection


def workflow_result(repository_id="repo-1"):
    return {
        "repository_id": repository_id,
        "indexed_commit": "commit-1",
        "proposal": {
            "repository_id": repository_id,
            "operation": "replace",
            "path": "app.py",
            "reason": "Update the file",
            "base_content": "old line\n",
            "base_sha256": "base-hash",
            "proposed_content": "new line\n",
            "proposed_sha256": "new-hash",
        },
        "analysis": "Analysis",
        "research": "Research",
        "plan": "Plan",
        "test_status": "not_run",
        "tests_passed": None,
        "test_summary": "Docker is not connected yet.",
        "debug_attempts": 0,
        "review": "Review the change.",
        "context_warnings": [],
    }


def test_run_saves_proposal_and_diff_is_available(database, monkeypatch):
    monkeypatch.setattr(
        service,
        "_run_workflow_for_task",
        lambda task: workflow_result(),
    )

    service.run_task("task-1")

    task = service.get_task("task-1")
    patch = patch_routes.get_task_diff("task-1")

    assert task["status"] == "proposed"
    assert task["error"] is None

    assert patch["status"] == "proposed"
    assert patch["files"][0]["path"] == "app.py"
    assert "-old line" in patch["files"][0]["diff"]
    assert "+new line" in patch["files"][0]["diff"]
    assert patch["test_results"]["status"] == "not_run"
    assert patch["review_findings"] == ["Review the change."]


def test_pending_task_has_no_diff(database):
    patch = patch_routes.get_task_diff("task-1")

    assert patch["status"] == "pending"
    assert patch["files"] == []


def test_workflow_failure_marks_task_failed(database, monkeypatch):
    def fail(task):
        raise RuntimeError("simulated workflow failure")

    monkeypatch.setattr(service, "_run_workflow_for_task", fail)

    service.run_task("task-1")

    task = service.get_task("task-1")

    assert task["status"] == "failed"
    assert task["error"] == "Task execution failed. Check backend logs."
    assert patch_routes.get_task_diff("task-1")["files"] == []


def test_wrong_repository_result_is_not_saved(database, monkeypatch):
    monkeypatch.setattr(
        service,
        "_run_workflow_for_task",
        lambda task: workflow_result(repository_id="repo-2"),
    )

    service.run_task("task-1")

    assert service.get_task("task-1")["status"] == "failed"
    assert patch_routes.get_task_diff("task-1")["files"] == []


def test_task_is_not_run_twice(database, monkeypatch):
    calls = []

    def fake_workflow(task):
        calls.append(task["id"])
        return workflow_result()

    monkeypatch.setattr(service, "_run_workflow_for_task", fake_workflow)

    service.run_task("task-1")
    service.run_task("task-1")

    assert calls == ["task-1"]
    assert service.get_task("task-1")["status"] == "proposed"


def test_completion_event_failure_does_not_erase_success(
    database,
    monkeypatch,
):
    monkeypatch.setattr(
        service,
        "_run_workflow_for_task",
        lambda task: workflow_result(),
    )

    def emit(**kwargs):
        if "Proposal created" in kwargs["message"]:
            raise RuntimeError("event storage unavailable")

    monkeypatch.setattr(service, "emit_event", emit)

    service.run_task("task-1")

    assert service.get_task("task-1")["status"] == "proposed"
    assert patch_routes.get_task_diff("task-1")["files"]


def test_unconfigured_tester_reports_not_run():
    result = service._tests_not_configured({})

    assert result["status"] == "not_run"
    assert "not connected" in result["summary"]