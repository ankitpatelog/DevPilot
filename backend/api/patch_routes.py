from fastapi import APIRouter

from backend.core.exceptions import FeatureUnavailableError
from backend.schemas.patch import PatchResponse
from backend.tasks.service import get_task


router = APIRouter(prefix="/tasks", tags=["patches"])


@router.get(
    "/{task_id}/diff",
    response_model=PatchResponse,
)
def get_task_diff(task_id: str) -> dict:
    get_task(task_id)

    # Honest placeholder until patch persistence is implemented.
    return {
        "status": "pending",
        "files": [],
        "test_results": None,
        "review_findings": [],
    }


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