import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from backend.core.events import emit_event
from backend.core.exceptions import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
)
from backend.database.connection import database_connection
from backend.repository.service import get_repository
from backend.schemas.task import EngineeringTaskRequest


logger = logging.getLogger(__name__)


def create_task(payload: EngineeringTaskRequest) -> dict:
    repository = get_repository(payload.repository_id)

    if repository["status"] != "ready":
        raise ConflictError("Repository must be ready before starting a task.")

    description = payload.description.strip()

    if not description:
        raise InvalidInputError("Task description cannot be empty.")

    task_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    with database_connection() as connection:
        connection.execute(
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
                task_id,
                payload.repository_id,
                description,
                payload.task_type.value,
                json.dumps(payload.target_files),
                "pending",
                created_at,
            ),
        )

    emit_event(
        task_id=task_id,
        stage="queued",
        message="Task created and queued.",
    )

    return get_task(task_id)


def get_task(task_id: str) -> dict:
    with database_connection() as connection:
        row = connection.execute(
            """
            SELECT
                id,
                repository_id,
                description,
                task_type,
                target_files_json,
                status,
                current_agent,
                error
            FROM engineering_tasks
            WHERE id = ?
            """,
            (task_id,),
        ).fetchone()

    if row is None:
        raise NotFoundError("Task not found.")

    task = dict(row)
    task["target_files"] = json.loads(task.pop("target_files_json"))
    task["plan"] = None

    return task


def run_task(task_id: str) -> None:
    """
    Placeholder for the future orchestration runner.

    Never reports success or creates a patch before the AI workflow exists.
    """
    try:
        with database_connection() as connection:
            connection.execute(
                """
                UPDATE engineering_tasks
                SET status = 'running'
                WHERE id = ? AND status = 'pending'
                """,
                (task_id,),
            )

        emit_event(
            task_id=task_id,
            stage="workflow",
            message="Task execution started.",
        )

        message = (
            "The AI engineering workflow has not been implemented yet. "
            "No code was generated or modified."
        )

        with database_connection() as connection:
            connection.execute(
                """
                UPDATE engineering_tasks
                SET status = 'unavailable', error = ?
                WHERE id = ?
                """,
                (message, task_id),
            )

        emit_event(
            task_id=task_id,
            stage="workflow",
            level="warning",
            message=message,
        )

    except Exception:
        logger.exception("Task runner failed: task_id=%s", task_id)

        with database_connection() as connection:
            connection.execute(
                """
                UPDATE engineering_tasks
                SET status = 'failed',
                    error = 'Task execution failed unexpectedly.'
                WHERE id = ?
                """,
                (task_id,),
            )