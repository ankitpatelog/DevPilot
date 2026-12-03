from __future__ import annotations

from typing import Any

from backend.repository import service as repository_service
from backend.tools.registry import ToolRegistry


# Initial read-only permissions. Adjust deliberately when the agent
# responsibilities are implemented; an unlisted agent is denied.
READ_AGENTS = frozenset(
    {
        "repository_analyst",
        "planner",
        "researcher",
        "coder",
        "debugger",
        "tester",
        "reviewer",
    }
)


def register_repository_tools(
    registry: ToolRegistry,
    *,
    repository_id: str,
) -> None:
    """
    Register read-only tools bound to one repository.

    repository_id must come from trusted application state, not from
    model-generated tool arguments.

    Tool errors from the repository service are allowed to propagate. The
    future orchestration layer should convert them to safe, structured
    tool responses.
    """
    if not repository_id or not repository_id.strip():
        raise ValueError("repository_id cannot be empty.")

    def list_files(*, path: str = "") -> dict[str, Any]:
        """List accepted immediate children of a repository directory."""
        return repository_service.get_tree(repository_id, path)

    def read_file(*, path: str) -> dict[str, Any]:
        """Read an accepted UTF-8 file from the repository."""
        return repository_service.read_file(repository_id, path)

    def get_file_metadata(*, path: str) -> dict[str, Any]:
        """
        Return metadata for an accepted file without returning its content.

        The current service reads the file to calculate its hash, so the
        existing file-size and UTF-8 restrictions still apply.
        """
        file_data = repository_service.read_file(repository_id, path)

        return {
            "path": file_data["path"],
            "language": file_data["language"],
            "size_bytes": file_data["size_bytes"],
            "hash": file_data["hash"],
        }

    def get_repository_structure() -> dict[str, Any]:
        """
        Return repository details and the root directory listing.

        Nested directories can be explored with list_files(path=...).
        """
        return {
            "repository": repository_service.get_repository(repository_id),
            "root": repository_service.get_tree(repository_id, ""),
        }

    registry.register(
        name="list_files",
        function=list_files,
        allowed_agents=READ_AGENTS,
    )
    registry.register(
        name="read_file",
        function=read_file,
        allowed_agents=READ_AGENTS,
    )
    registry.register(
        name="get_file_metadata",
        function=get_file_metadata,
        allowed_agents=READ_AGENTS,
    )
    registry.register(
        name="get_repository_structure",
        function=get_repository_structure,
        allowed_agents=READ_AGENTS,
    )