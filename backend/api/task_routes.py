from fastapi import APIRouter, BackgroundTasks, Query, status

from backend.core.events import get_events
from backend.schemas.events import AgentEventListResponse
from backend.schemas.task import (
    EngineeringTaskRequest,
    EngineeringTaskResponse,
)
from backend.tasks import service


router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post(
    "",
    response_model=EngineeringTaskResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_task(
    payload: EngineeringTaskRequest,
    background_tasks: BackgroundTasks,
) -> dict:
    task = service.create_task(payload)

    background_tasks.add_task(
        service.run_task,
        task["id"],
    )

    return task


@router.get(
    "/{task_id}",
    response_model=EngineeringTaskResponse,
)
def get_task(task_id: str) -> dict:
    return service.get_task(task_id)


@router.get(
    "/{task_id}/events",
    response_model=AgentEventListResponse,
)
def get_task_events(
    task_id: str,
    after: int = Query(default=0, ge=0),
) -> dict:
    # Return 404 for an unknown task instead of an empty event list.
    service.get_task(task_id)

    return {
        "events": get_events(
            task_id=task_id,
            after=after,
        )
    }