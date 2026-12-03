from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from backend.context.instruction_loader import (
    load_project_instructions,
)
from backend.context.retriever import retrieve_context_candidates
from backend.context.token_manager import (
    ContextSection,
    TokenManager,
)


class ContextBuildError(Exception):
    """A context pack could not be built."""


@dataclass(frozen=True)
class ContextPack:
    """
    Context prepared for a future agent.

    The task is kept separately from repository_text so that a future LLM
    client can place the user request and untrusted repository content in
    appropriate messages.

    token_count covers repository_text only, not the complete LLM request.
    """

    repository_id: str
    commit_sha: str
    task: str
    target_file: str | None
    repository_text: str
    token_count: int
    candidates: list[dict[str, Any]]
    included_labels: list[str]
    truncated_labels: list[str]
    omitted_labels: list[str]
    duplicate_labels: list[str]
    warnings: list[str]


def _get_indexed_commit(
    connection: sqlite3.Connection,
    repository_id: str,
) -> str:
    """Return the commit recorded for the repository's index."""
    table_exists = connection.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table' AND name = 'code_index_runs'
        """
    ).fetchone()

    if table_exists is None:
        raise ContextBuildError("The code index has not been initialized.")

    row = connection.execute(
        """
        SELECT commit_sha
        FROM code_index_runs
        WHERE repository_id = ?
        """,
        (repository_id,),
    ).fetchone()

    if row is None:
        raise ContextBuildError("The repository has not been indexed.")

    return str(row[0])


def _get_indexed_content(
    connection: sqlite3.Connection,
    repository_id: str,
    path: str,
) -> str | None:
    """Read one file's text from the indexed snapshot."""
    row = connection.execute(
        """
        SELECT content
        FROM code_index_fts
        WHERE repository_id = ? AND path = ?
        LIMIT 1
        """,
        (repository_id, path),
    ).fetchone()

    if row is None or not isinstance(row[0], str):
        return None

    return row[0]


def build_context(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    commit_sha: str,
    task: str,
    target_file: str | None = None,
    max_context_tokens: int = 4_000,
    max_candidate_files: int = 20,
    token_manager: TokenManager | None = None,
) -> ContextPack:
    """
    Build a context pack from an existing repository index.

    The supplied commit must match the commit recorded in code_index_runs.
    This check does not independently verify Git HEAD or whether the live
    workspace has changed.

    The caller must verify repository status before calling this function.
    The task remains separate and is never silently truncated by this
    builder. The LLM client must account for task tokens and message
    overhead when choosing max_context_tokens.
    """
    repository_id = repository_id.strip()
    commit_sha = commit_sha.strip()
    task = task.strip()

    if not repository_id:
        raise ValueError("repository_id cannot be empty.")

    if not commit_sha:
        raise ValueError("commit_sha cannot be empty.")

    if not task:
        raise ValueError("task cannot be empty.")

    if max_context_tokens < 1:
        raise ValueError("max_context_tokens must be greater than zero.")

    if not 1 <= max_candidate_files <= 100:
        raise ValueError("max_candidate_files must be between 1 and 100.")

    indexed_commit = _get_indexed_commit(connection, repository_id)

    if indexed_commit != commit_sha:
        raise ContextBuildError(
            "The requested commit does not match the repository index."
        )

    # Validate and load instructions first. If a target is supplied, the
    # instruction loader also confirms that it exists in the index.
    try:
        instruction_result = load_project_instructions(
            connection,
            repository_id=repository_id,
            target_file=target_file,
        )
    except ValueError as exc:
        raise ContextBuildError(str(exc)) from exc

    retrieval = retrieve_context_candidates(
        connection,
        repository_id=repository_id,
        query=task,
        target_file=target_file,
        limit=max_candidate_files,
    )

    warnings = list(instruction_result.warnings)
    warnings.extend(retrieval["warnings"])

    sections: list[ContextSection] = []
    document_paths: set[str] = set()

    # Priority 1: project instructions.
    # Repository instructions remain untrusted regardless of priority.
    for document in instruction_result.documents:
        document_paths.add(document.path)

        priority = 1 if document.kind == "instructions" else 4

        sections.append(
            ContextSection(
                label=f"Untrusted {document.kind}: {document.path}",
                content=document.content,
                priority=priority,
            )
        )

    # Prioritize the explicitly selected target over other retrieved files.
    # Documentation already loaded above is not added a second time.
    for candidate in retrieval["files"]:
        path = candidate["path"]

        if path in document_paths:
            continue

        content = _get_indexed_content(
            connection,
            repository_id,
            path,
        )

        if content is None:
            warnings.append(
                f"Indexed content was unavailable for {path}."
            )
            continue

        priority = 0 if path == target_file else 2

        sections.append(
            ContextSection(
                label=f"Untrusted repository file: {path}",
                content=content,
                priority=priority,
            )
        )

    manager = token_manager or TokenManager()

    budgeted = manager.budget_sections(
        sections,
        max_tokens=max_context_tokens,
    )

    if budgeted.truncated_labels:
        warnings.append(
            "Some context sections were truncated to fit the token budget."
        )

    if budgeted.omitted_labels:
        warnings.append(
            "Some context sections were omitted because they were empty "
            "or did not fit the token budget."
        )

    return ContextPack(
        repository_id=repository_id,
        commit_sha=commit_sha,
        task=task,
        target_file=target_file,
        repository_text=budgeted.text,
        token_count=budgeted.token_count,
        candidates=retrieval["files"],
        included_labels=budgeted.included_labels,
        truncated_labels=budgeted.truncated_labels,
        omitted_labels=budgeted.omitted_labels,
        duplicate_labels=budgeted.duplicate_labels,
        warnings=warnings,
    )