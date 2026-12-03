from fastapi import APIRouter, BackgroundTasks, status

from backend.repository import service
from backend.schemas.repository import (
    RepositoryConnectRequest,
    RepositoryResponse,
)


router = APIRouter(prefix="/repositories", tags=["repositories"])


@router.post(
    "/connect",
    response_model=RepositoryResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def connect_repository(
    payload: RepositoryConnectRequest,
    background_tasks: BackgroundTasks,
) -> dict:
    repository = service.create_repository(payload.url)

    background_tasks.add_task(
        service.clone_repository,
        repository["id"],
    )

    return repository


@router.get(
    "/{repository_id}",
    response_model=RepositoryResponse,
)
def get_repository(repository_id: str) -> dict:
    return service.get_repository(repository_id)