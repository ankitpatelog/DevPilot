"""
Routes for viewing and reviewing proposed changes.

Rejection does not modify repository files. Approval remains disabled until
safe live-workspace application is implemented.
"""

from fastapi import APIRouter
from backend.tasks.approval import (
    ApprovalCheckError,
    apply_approved_replacement,
)

from backend.core.exceptions import ConflictError, FeatureUnavailableError
from backend.database.connection import database_connection
from backend.schemas.patch import PatchResponse
from backend.tasks.proposal_store import (
    build_patch_response,
    get_task_proposal,
)
from backend.tasks.service import get_task


router = APIRouter(prefix="/tasks", tags=["patches"])


@router.get(
    "/{task_id}/diff",
    response_model=PatchResponse,
)
def get_task_diff(task_id: str) -> dict:
    task = get_task(task_id)

    with database_connection() as connection:
        result = get_task_proposal(connection, task_id=task_id)

    if result is None:
        return {
            "status": task["status"],
            "files": [],
            "test_results": None,
            "review_findings": [],
        }

    response = build_patch_response(result)

    # Show the current task status, including "rejected".
    response["status"] = task["status"]

    return response


@router.post("/{task_id}/approve")
@router.post("/{task_id}/approve")
def approve_task(task_id: str) -> dict:
    try:
        return apply_approved_replacement(task_id)
    except ApprovalCheckError as exc:
        raise ConflictError(str(exc)) from exc

@router.post("/{task_id}/reject")
def reject_task(task_id: str) -> dict:
    """
    Reject a saved proposal without modifying repository files.

    The conditional update prevents a proposal from being rejected twice
    or rejected while the task is still running.
    """
    get_task(task_id)

    with database_connection() as connection:
        proposal = get_task_proposal(connection, task_id=task_id)

        if proposal is None:
            raise ConflictError("This task has no proposal to reject.")

        cursor = connection.execute(
            """
            UPDATE engineering_tasks
            SET status = 'rejected',
                current_agent = NULL
            WHERE id = ? AND status = 'proposed'
            """,
            (task_id,),
        )

        if cursor.rowcount != 1:
            raise ConflictError(
                "Only a task with a proposed change can be rejected."
            )

    return {
        "task_id": task_id,
        "status": "rejected",
        "message": "Proposal rejected. No repository files were changed.",
    }