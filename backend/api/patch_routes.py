from fastapi import APIRouter

from backend.core.exceptions import FeatureUnavailableError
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
    # Preserve the existing 404 behavior for an unknown task.
    get_task(task_id)

    with database_connection() as connection:
        result = get_task_proposal(connection, task_id=task_id)

    if result is None:
        return {
            "status": "pending",
            "files": [],
            "test_results": None,
            "review_findings": [],
        }

    return build_patch_response(result)


@router.post("/{task_id}/approve")
def approve_task(task_id: str) -> dict:
    get_task(task_id)

    raise FeatureUnavailableError(
        "Patch approval is not implemented yet. No files were changed."
    )


@router.post("/{task_id}/reject")
def reject_task(task_id: str) -> dict:
    get_task(task_id)

    raise FeatureUnavailableError(
        "Patch rejection is not implemented yet."
    )