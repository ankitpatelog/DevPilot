"""
Task creation and background execution.

The workflow produces and stores a proposal. It does not apply changes to
the live repository.

FastAPI BackgroundTasks runs in-process and is not a durable job queue.
"""

import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from backend.agents.llm_agents import build_llm_agents, create_openai_model
from backend.agents.repository_workflow import run_repository_workflow
from backend.config import get_settings
from backend.core.events import emit_event
from backend.core.exceptions import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
)
from backend.database.connection import database_connection
from backend.repository.service import get_repository
from backend.schemas.task import EngineeringTaskRequest
from backend.tasks.proposal_store import save_task_proposal
from backend.agents.docker_tester import make_docker_tester
from backend.tools.execution_policy import ExecutionPolicy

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


def _tests_not_configured(state: dict) -> dict:
    """
    Temporary tester until Docker is connected to task configuration.

    Never report tests as passed when no tests have been run.
    """
    return {
        "status": "not_run",
        "summary": "Docker testing is not connected to task execution yet.",
    }

def _select_tester(settings, *, repository_id: str, commit_sha: str):
    """
    Use Docker when a trusted sandbox image is configured.

    The backend chooses the command and image; the model cannot choose them.
    """
    if not settings.sandbox_image:
        return _tests_not_configured

    policy = ExecutionPolicy(
        image=settings.sandbox_image.strip(),
        timeout_seconds=min(settings.execution_timeout_seconds, 600),
    )

    # Return exit code 127 if pytest is missing. The Docker tester
    # interprets that as "not_run", not as a passing test.
    pytest_script = (
        "import importlib.util, runpy, sys; "
        "spec = importlib.util.find_spec('pytest'); "
        "print('pytest is not installed in the sandbox image', "
        "file=sys.stderr) if spec is None else None; "
        "sys.exit(127) if spec is None else None; "
        "sys.argv = ['pytest', '-p', 'no:cacheprovider']; "
        "runpy.run_module('pytest', run_name='__main__')"
    )

    return make_docker_tester(
        repository_id=repository_id,
        commit_sha=commit_sha,
        policy=policy,
        command=["python", "-B", "-c", pytest_script],
    )

def _run_workflow_for_task(task: dict) -> dict:
    """
    Run the multi-agent workflow for a ready repository.

    Only one target file is supported in this first integration. An empty
    target list lets the context retriever select relevant files.
    """
    settings = get_settings()

    if settings.llm_api_key is None:
        raise ValueError(
            "LLM_API_KEY is not configured. Add it to the project .env file."
        )

    api_key = settings.llm_api_key.get_secret_value()

    if not api_key.strip():
        raise ValueError(
            "LLM_API_KEY is empty. Add it to the project .env file."
        )

    target_files = task["target_files"]

    if len(target_files) > 1:
        raise ValueError(
            "This workflow currently supports at most one target file."
        )

    target_file = target_files[0] if target_files else None

    repository = get_repository(task["repository_id"])

    if repository["status"] != "ready":
        raise ValueError("Repository is no longer ready.")

    commit_sha = repository.get("commit_sha")

    if not isinstance(commit_sha, str) or not commit_sha.strip():
        raise ValueError("Repository does not have an indexed commit.")

    model = create_openai_model(
        model_name=settings.llm_model,
        api_key=api_key,
    )

    tester = _select_tester(
        settings,
        repository_id=task["repository_id"],
        commit_sha=commit_sha,
    )

    agents = build_llm_agents(
        model=model,
        tester=tester,
    )

    return run_repository_workflow(
        repository_id=task["repository_id"],
        commit_sha=commit_sha,
        task=task["description"],
        target_file=target_file,
        agents=agents,
        max_debug_attempts=min(settings.max_agent_retries, 3),
    )


def run_task(task_id: str) -> None:
    """
    Claim a pending task, run the workflow and store its proposal.

    A task can be claimed only once. The proposal and final task status are
    saved in the same database transaction.

    Errors are recorded without exposing API keys or provider response
    details to the frontend.
    """
    try:
        with database_connection() as connection:
            cursor = connection.execute(
                """
                UPDATE engineering_tasks
                SET status = 'running', error = NULL
                WHERE id = ? AND status = 'pending'
                """,
                (task_id,),
            )
            claimed = cursor.rowcount == 1

        # Another runner may already have claimed the task, or the task may
        # no longer be pending. Do not run it twice.
        if not claimed:
            return

        emit_event(
            task_id=task_id,
            stage="workflow",
            message="Multi-agent workflow started.",
        )

        task = get_task(task_id)
        result = _run_workflow_for_task(task)

        proposal = result.get("proposal")

        if (
            result.get("repository_id") != task["repository_id"]
            or not isinstance(proposal, dict)
            or proposal.get("repository_id") != task["repository_id"]
        ):
            raise ValueError("Workflow result belongs to a different repository.")

        with database_connection() as connection:
            # Confirm the task is still running before saving its result.
            row = connection.execute(
                """
                SELECT status
                FROM engineering_tasks
                WHERE id = ?
                """,
                (task_id,),
            ).fetchone()

            if row is None or row["status"] != "running":
                raise ValueError("Task is no longer running.")

            save_task_proposal(
                connection,
                task_id=task_id,
                result=result,
            )

            connection.execute(
                """
                UPDATE engineering_tasks
                SET status = 'proposed',
                    current_agent = NULL,
                    error = NULL
                WHERE id = ? AND status = 'running'
                """,
                (task_id,),
            )

        # An event failure must not turn an already-saved proposal into a
        # failed task.
        try:
            emit_event(
                task_id=task_id,
                stage="workflow",
                message=(
                    "Proposal created. Check the displayed test result. "
                    "No repository files have been changed."
                ),
            )
        except Exception:
            logger.exception(
                "Could not record completion event for task_id=%s",
                task_id,
            )

    except Exception:
        logger.exception("Task runner failed: task_id=%s", task_id)

        try:
            with database_connection() as connection:
                connection.execute(
                    """
                    UPDATE engineering_tasks
                    SET status = 'failed',
                        current_agent = NULL,
                        error = 'Task execution failed. Check backend logs.'
                    WHERE id = ? AND status = 'running'
                    """,
                    (task_id,),
                )

            emit_event(
                task_id=task_id,
                stage="workflow",
                level="error",
                message=(
                    "Task execution failed. No repository files were changed."
                ),
            )
        except Exception:
            logger.exception(
                "Could not record task failure: task_id=%s",
                task_id,
            )