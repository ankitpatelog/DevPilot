from fastapi import APIRouter, Query

from backend.repository import service
from backend.schemas.repository import (
    RepositoryFileResponse,
    RepositoryTreeResponse,
)


router = APIRouter(prefix="/repositories", tags=["repository files"])


@router.get(
    "/{repository_id}/tree",
    response_model=RepositoryTreeResponse,
)
def get_repository_tree(
    repository_id: str,
    path: str = Query(default="", max_length=4096),
) -> dict:
    return service.get_tree(repository_id, path)


@router.get(
    "/{repository_id}/file",
    response_model=RepositoryFileResponse,
)
def get_repository_file(
    repository_id: str,
    path: str = Query(min_length=1, max_length=4096),
) -> dict:
    return service.read_file(repository_id, path)