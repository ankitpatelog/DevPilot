from datetime import datetime, timezone

from backend.database.connection import database_connection


def emit_event(
    *,
    task_id: str,
    stage: str,
    message: str,
    agent: str | None = None,
    level: str = "info",
) -> int:
    """Persist an event and return its monotonically increasing ID."""
    timestamp = datetime.now(timezone.utc).isoformat()

    with database_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO workflow_events (
                task_id, timestamp, stage, agent, level, message
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task_id, timestamp, stage, agent, level, message),
        )

        return int(cursor.lastrowid)


def get_events(
    task_id: str,
    after: int = 0,
    limit: int = 100,
) -> list[dict]:
    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT id, task_id, timestamp, stage, agent, level, message
            FROM workflow_events
            WHERE task_id = ? AND id > ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (task_id, after, limit),
        ).fetchall()

    return [dict(row) for row in rows]