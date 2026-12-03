from fastapi import APIRouter, Query

from backend.core.exceptions import ConflictError, InvalidInputError
from backend.database.connection import database_connection
from backend.repository.indexer import search_code, search_symbols
from backend.repository.report import build_architecture_report
from backend.repository.service import get_repository
from backend.schemas.repository import (
    ArchitectureReportResponse,
    CodeSearchResponse,
    SymbolSearchResponse,
)

from backend.core.exceptions import NotFoundError
from backend.repository.dependency_graph import build_dependency_graph
from backend.repository.parser import parse_source


from backend.schemas.repository import (
    ArchitectureReportResponse,
    CodeSearchResponse,
    DependencyResponse,
    SymbolSearchResponse,
)

from dataclasses import asdict

from backend.context.context_builder import (
    ContextBuildError,
    build_context,
)

from backend.schemas.repository import (
    ArchitectureReportResponse,
    CodeSearchResponse,
    ContextPreviewRequest,
    ContextPreviewResponse,
    DependencyResponse,
    SymbolSearchResponse,
)

router = APIRouter(
    prefix="/repositories",
    tags=["repository intelligence"],
)


def _get_ready_repository(repository_id: str) -> dict:
    """Ensure the repository exists and completed ingestion."""
    repository = get_repository(repository_id)

    if repository["status"] != "ready":
        raise ConflictError(
            "Repository is not ready. Wait for ingestion to complete."
        )

    if not repository.get("commit_sha"):
        raise ConflictError(
            "Repository has no recorded commit SHA."
        )

    return repository


def _require_current_index(connection, repository: dict) -> None:
    """
    Check that an index exists for the repository's recorded commit.

    This compares recorded SHAs. It does not independently verify Git HEAD
    or check whether workspace files have changed since indexing.
    """
    table = connection.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table' AND name = 'code_index_runs'
        """
    ).fetchone()

    if table is None:
        raise ConflictError(
            "This repository has not been indexed. Reconnect it to build an index."
        )

    row = connection.execute(
        """
        SELECT commit_sha
        FROM code_index_runs
        WHERE repository_id = ?
        """,
        (repository["id"],),
    ).fetchone()

    if row is None:
        raise ConflictError(
            "This repository has not been indexed. Reconnect it to build an index."
        )

    if row["commit_sha"] != repository["commit_sha"]:
        raise ConflictError(
            "The code index is for a different commit. Reconnect the repository."
        )


@router.get(
    "/{repository_id}/search/code",
    response_model=CodeSearchResponse,
)
def search_repository_code(
    repository_id: str,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    repository = _get_ready_repository(repository_id)

    with database_connection() as connection:
        _require_current_index(connection, repository)

        try:
            results = search_code(
                connection,
                repository_id=repository_id,
                query=q,
                limit=limit,
            )
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from exc

    return {"results": results}


@router.get(
    "/{repository_id}/search/symbols",
    response_model=SymbolSearchResponse,
)
def search_repository_symbols(
    repository_id: str,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    repository = _get_ready_repository(repository_id)

    with database_connection() as connection:
        _require_current_index(connection, repository)

        results = search_symbols(
            connection,
            repository_id=repository_id,
            query=q,
            limit=limit,
        )

    return {"results": results}


@router.get(
    "/{repository_id}/report",
    response_model=ArchitectureReportResponse,
)
def get_architecture_report(repository_id: str) -> dict:
    repository = _get_ready_repository(repository_id)

    with database_connection() as connection:
        metadata_row = connection.execute(
            """
            SELECT 1
            FROM repository_project_metadata
            WHERE repository_id = ?
            """,
            (repository_id,),
        ).fetchone()

        if metadata_row is None:
            raise ConflictError(
                "Project metadata is unavailable. Reconnect the repository."
            )

        rows = connection.execute(
            """
            SELECT path
            FROM repository_files
            WHERE repository_id = ?
            ORDER BY path
            """,
            (repository_id,),
        ).fetchall()

    scanned_files = [{"path": row["path"]} for row in rows]

    return build_architecture_report(
        repository_id=repository_id,
        commit_sha=repository["commit_sha"],
        project_metadata=repository["project_metadata"],
        scanned_files=scanned_files,
    )
    

@router.get(
    "/{repository_id}/dependencies",
    response_model=DependencyResponse,
)
def get_repository_dependencies(
    repository_id: str,
    path: str = Query(min_length=1, max_length=4096),
) -> dict:
    """
    Build an approximate dependency graph from the indexed source snapshot.

    Only languages supported by the parser can contribute graph edges.
    The graph is rebuilt for each request in this first implementation.
    """
    repository = _get_ready_repository(repository_id)

    with database_connection() as connection:
        _require_current_index(connection, repository)

        requested_file = connection.execute(
            """
            SELECT 1
            FROM code_index_files
            WHERE repository_id = ? AND path = ?
            """,
            (repository_id, path),
        ).fetchone()

        if requested_file is None:
            raise NotFoundError(
                "File is not present in the repository index."
            )

        rows = connection.execute(
            """
            SELECT path, content
            FROM code_index_fts
            WHERE repository_id = ?
            ORDER BY path
            """,
            (repository_id,),
        ).fetchall()

    # Parsing happens after the database connection is closed.
    parsed_files = [
        parse_source(row["path"], row["content"])
        for row in rows
    ]

    graph = build_dependency_graph(parsed_files)

    parse_issues = [
        {
            "path": result["file"],
            "status": result["status"],
        }
        for result in parsed_files
        if result["status"] in {"error", "partial"}
    ]

    return {
        "repository_id": repository_id,
        "commit_sha": repository["commit_sha"],
        "path": path,
        "dependencies": graph.dependencies_of(path),
        "importers": graph.importers_of(path),
        "affected_files": graph.affected_files(path),
        "unresolved_import_count": len(graph.unresolved_imports),
        "parse_issues": parse_issues,
    }
    
    
@router.post(
    "/{repository_id}/context-preview",
    response_model=ContextPreviewResponse,
)
def preview_repository_context(
    repository_id: str,
    payload: ContextPreviewRequest,
) -> dict:
    """
    Build a read-only preview from the repository's indexed snapshot.

    This endpoint does not start a task or call an LLM.
    """
    repository = _get_ready_repository(repository_id)

    if not payload.task.strip():
        raise InvalidInputError("Task cannot be empty.")

    try:
        with database_connection() as connection:
            _require_current_index(connection, repository)

            pack = build_context(
                connection,
                repository_id=repository_id,
                commit_sha=repository["commit_sha"],
                task=payload.task,
                target_file=payload.target_file,
                max_context_tokens=payload.max_context_tokens,
                max_candidate_files=payload.max_candidate_files,
            )

    except ContextBuildError as exc:
        # For example, a requested target is not in the index.
        raise InvalidInputError(str(exc)) from exc

    return asdict(pack)