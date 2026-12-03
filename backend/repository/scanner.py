from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from backend.repository.file_filter import check_entry


class RepositoryScanError(Exception):
    """The repository could not be scanned."""


def _sha256_file(
    file_path: Path,
    *,
    max_file_size_bytes: int,
) -> tuple[str, int]:
    """
    Hash a file in chunks and return its SHA-256 hash and byte count.

    The byte limit is checked while reading because the file may have
    changed since the filter inspected it.
    """
    digest = hashlib.sha256()
    bytes_read = 0

    with file_path.open("rb") as file:
        while True:
            chunk = file.read(64 * 1024)

            if not chunk:
                break

            bytes_read += len(chunk)

            if bytes_read > max_file_size_bytes:
                raise RepositoryScanError(
                    "File exceeded the size limit while being scanned."
                )

            digest.update(chunk)

    return digest.hexdigest(), bytes_read


def scan_repository(
    repository_root: Path,
    *,
    max_file_size_bytes: int = 1_048_576,
) -> dict[str, Any]:
    """
    Scan a repository and return a filtered tree and file metadata.

    Returned paths are repository-relative and use forward slashes, including
    on Windows.

    The scan is an observation of the working directory, not a filesystem
    snapshot. Do not modify the repository while scanning.
    """
    if max_file_size_bytes <= 0:
        raise ValueError("max_file_size_bytes must be greater than zero.")

    root = Path(repository_root)

    if root.is_symlink() or not root.is_dir():
        raise RepositoryScanError(
            "Repository root must be an existing, non-symlink directory."
        )

    root = root.resolve()

    tree: dict[str, Any] = {
        "name": root.name,
        "path": "",
        "type": "directory",
        "children": [],
    }

    # Maps a relative directory path to its tree node.
    directory_nodes: dict[str, dict[str, Any]] = {"": tree}

    files: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    def on_walk_error(error: OSError) -> None:
        # A partial scan should not be reported as a complete one.
        raise RepositoryScanError(
            f"Could not traverse the repository: {error}"
        ) from error

    for directory, directory_names, file_names in os.walk(
        root,
        topdown=True,
        onerror=on_walk_error,
        followlinks=False,
    ):
        current_directory = Path(directory)
        relative_directory = (
            ""
            if current_directory == root
            else current_directory.relative_to(root).as_posix()
        )

        parent_node = directory_nodes[relative_directory]
        accepted_directories: list[str] = []

        # Sorting makes output stable across platforms.
        for directory_name in sorted(directory_names, key=str.lower):
            directory_path = current_directory / directory_name
            relative_path = directory_path.relative_to(root).as_posix()

            result = check_entry(
                root,
                directory_path,
                max_file_size_bytes=max_file_size_bytes,
            )

            if not result.allowed:
                skipped.append(
                    {
                        "path": relative_path,
                        "reason": result.reason,
                    }
                )
                continue

            node: dict[str, Any] = {
                "name": directory_name,
                "path": relative_path,
                "type": "directory",
                "children": [],
            }

            parent_node["children"].append(node)
            directory_nodes[relative_path] = node
            accepted_directories.append(directory_name)

        # os.walk only descends into directories left in this list.
        directory_names[:] = accepted_directories

        for file_name in sorted(file_names, key=str.lower):
            file_path = current_directory / file_name
            relative_path = file_path.relative_to(root).as_posix()

            result = check_entry(
                root,
                file_path,
                max_file_size_bytes=max_file_size_bytes,
            )

            if not result.allowed:
                skipped.append(
                    {
                        "path": relative_path,
                        "reason": result.reason,
                    }
                )
                continue

            try:
                content_hash, size_bytes = _sha256_file(
                    file_path,
                    max_file_size_bytes=max_file_size_bytes,
                )
            except (OSError, RepositoryScanError):
                skipped.append(
                    {
                        "path": relative_path,
                        "reason": "unreadable_or_changed",
                    }
                )
                continue

            file_record = {
                "path": relative_path,
                "extension": file_path.suffix.lower(),
                "size_bytes": size_bytes,
                "hash": content_hash,
            }

            files.append(file_record)

            parent_node["children"].append(
                {
                    "name": file_name,
                    "path": relative_path,
                    "type": "file",
                }
            )

    return {
        "tree": tree,
        "files": files,
        "total_files": len(files),
        "skipped": skipped,
    }