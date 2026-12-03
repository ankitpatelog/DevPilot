from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal


DocumentKind = Literal["instructions", "documentation"]


@dataclass(frozen=True)
class ProjectDocument:
    """
    Repository content to include as untrusted context.

    `truncated` indicates that the content was shortened to stay within
    the character budget.
    """

    path: str
    kind: DocumentKind
    content: str
    truncated: bool


@dataclass(frozen=True)
class InstructionLoadResult:
    documents: list[ProjectDocument]
    warnings: list[str]


def _validate_target_file(target_file: str) -> PurePosixPath:
    """Validate the format of a repository-relative target path."""
    if not target_file or "\x00" in target_file or "\\" in target_file:
        raise ValueError("target_file must be a repository-relative path.")

    path = PurePosixPath(target_file)

    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("target_file must stay inside the repository.")

    return path


def _instruction_paths(
    target_file: PurePosixPath | None,
) -> list[tuple[str, DocumentKind]]:
    """
    Return candidate paths in priority order.

    Root instructions are followed by nested instructions from the
    repository root toward the target file's directory. Documentation
    comes after instructions.
    """
    paths: list[tuple[str, DocumentKind]] = [
        ("AGENTS.md", "instructions"),
    ]

    if target_file is not None:
        parent_parts = target_file.parent.parts

        for index in range(1, len(parent_parts) + 1):
            directory = PurePosixPath(*parent_parts[:index])
            paths.append(
                ((directory / "AGENTS.md").as_posix(), "instructions")
            )

    paths.extend(
        [
            ("README.md", "documentation"),
            ("CONTRIBUTING.md", "documentation"),
            ("docs/CONTRIBUTING.md", "documentation"),
        ]
    )

    return paths


def load_project_instructions(
    connection: sqlite3.Connection,
    *,
    repository_id: str,
    target_file: str | None = None,
    max_total_chars: int = 40_000,
    max_document_chars: int = 12_000,
) -> InstructionLoadResult:
    """
    Load applicable project documents from the existing SQLite index.

    The caller must verify that the index exists and corresponds to the
    repository's recorded revision.

    When target_file is supplied, it must be present in the index. Nested
    AGENTS.md files are loaded only from its ancestor directories.

    Character limits are output-size controls, not model token limits.
    Token budgeting will be handled separately in Step 5.3.
    """
    if not repository_id.strip():
        raise ValueError("repository_id cannot be empty.")

    if max_total_chars < 1:
        raise ValueError("max_total_chars must be greater than zero.")

    if max_document_chars < 1:
        raise ValueError("max_document_chars must be greater than zero.")

    parsed_target: PurePosixPath | None = None

    if target_file is not None:
        parsed_target = _validate_target_file(target_file)

        target_row = connection.execute(
            """
            SELECT 1
            FROM code_index_files
            WHERE repository_id = ? AND path = ?
            """,
            (repository_id, parsed_target.as_posix()),
        ).fetchone()

        if target_row is None:
            raise ValueError("target_file is not present in the index.")

    documents: list[ProjectDocument] = []
    warnings: list[str] = []
    remaining = max_total_chars

    for path, kind in _instruction_paths(parsed_target):
        row = connection.execute(
            """
            SELECT content
            FROM code_index_fts
            WHERE repository_id = ? AND path = ?
            LIMIT 1
            """,
            (repository_id, path),
        ).fetchone()

        if row is None:
            continue

        content = row[0]

        if not isinstance(content, str):
            warnings.append(f"Could not load text content for {path}.")
            continue

        if remaining == 0:
            warnings.append(
                "The total character budget was reached; "
                "some project documents were omitted."
            )
            break

        allowed_chars = min(max_document_chars, remaining)
        selected_content = content[:allowed_chars]
        truncated = len(selected_content) < len(content)

        documents.append(
            ProjectDocument(
                path=path,
                kind=kind,
                content=selected_content,
                truncated=truncated,
            )
        )

        remaining -= len(selected_content)

        if truncated:
            warnings.append(f"{path} was truncated to fit the character budget.")

    return InstructionLoadResult(
        documents=documents,
        warnings=warnings,
    )