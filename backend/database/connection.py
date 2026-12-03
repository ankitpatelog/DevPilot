import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from backend.config import get_settings


def _database_path() -> Path:
    return get_settings().database_path


@contextmanager
def database_connection() -> Iterator[sqlite3.Connection]:
    """
    Create a short-lived connection.

    Each request/background operation gets its own connection, which avoids
    sharing one SQLite connection between threads.
    """
    connection = sqlite3.connect(
        str(_database_path()),
        timeout=10,
    )
    connection.row_factory = sqlite3.Row

    try:
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    database_path = _database_path()
    database_path.parent.mkdir(parents=True, exist_ok=True)

    with database_connection() as connection:
        connection.execute("PRAGMA journal_mode = WAL")

        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS repositories (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                status TEXT NOT NULL,
                commit_sha TEXT,
                error TEXT,
                created_at TEXT NOT NULL
            );
            
            CREATE TABLE IF NOT EXISTS repository_project_metadata (
            repository_id TEXT PRIMARY KEY,
            metadata_json TEXT NOT NULL,
            FOREIGN KEY (repository_id) REFERENCES repositories(id)
            );

            CREATE TABLE IF NOT EXISTS repository_files (
            repository_id TEXT NOT NULL,
            path TEXT NOT NULL,
            extension TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            PRIMARY KEY (repository_id, path),
            FOREIGN KEY (repository_id) REFERENCES repositories(id)
            );

            CREATE TABLE IF NOT EXISTS engineering_tasks (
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

            CREATE TABLE IF NOT EXISTS workflow_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                stage TEXT NOT NULL,
                agent TEXT,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES engineering_tasks(id)
            );

            CREATE INDEX IF NOT EXISTS idx_workflow_events_task_id_id
            ON workflow_events(task_id, id);
            """
        )


def mark_interrupted_work() -> None:
    """
    Do not silently resume operations that were running before shutdown.

    This first version supports one backend instance.
    """
    with database_connection() as connection:
        connection.execute(
            """
            UPDATE repositories
            SET status = 'failed',
                error = 'Repository processing was interrupted by a restart.'
            WHERE status IN ('pending', 'cloning', 'processing')
            """
        )

        connection.execute(
            """
            UPDATE engineering_tasks
            SET status = 'interrupted',
                error = 'Task processing was interrupted by a restart.'
            WHERE status IN ('pending', 'running')
            """
        )