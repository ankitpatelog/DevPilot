"""
Store one workflow proposal per task and generate a display diff.

This module does not apply changes to a repository.

The stored proposal contains source code and should be treated as potentially
sensitive. This application currently has no authentication and is intended
to run locally.
"""

from __future__ import annotations

import difflib
import json
import sqlite3
from typing import Any, Dict, Optional


class ProposalStoreError(ValueError):
    """The workflow result cannot be stored or displayed."""


def initialize_proposal_storage(connection: sqlite3.Connection) -> None:
    """
    Create the proposal table if needed.

    The caller controls the transaction. A task can have only one stored
    result; replacing an existing proposal requires an explicit future design.
    """
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS task_proposals (
            task_id TEXT PRIMARY KEY,
            result_json TEXT NOT NULL,
            FOREIGN KEY (task_id) REFERENCES engineering_tasks(id)
        )
        """
    )


def _validate_result(result: Dict[str, Any]) -> None:
    if not isinstance(result, dict):
        raise ProposalStoreError("workflow result must be a dictionary")

    proposal = result.get("proposal")

    if not isinstance(proposal, dict):
        raise ProposalStoreError("workflow result must contain a proposal")

    operation = proposal.get("operation")
    path = proposal.get("path")
    base_content = proposal.get("base_content")
    proposed_content = proposal.get("proposed_content")

    if operation not in ("create", "replace", "delete"):
        raise ProposalStoreError("proposal has an invalid operation")

    if not isinstance(path, str) or not path.strip():
        raise ProposalStoreError("proposal must contain a path")

    # These checks are for displaying and storing results. They do not replace
    # the existing proposal tool's path, content, or repository validation.
    if operation == "create":
        if base_content is not None or not isinstance(proposed_content, str):
            raise ProposalStoreError("invalid create proposal content")

    elif operation == "replace":
        if not isinstance(base_content, str) or not isinstance(
            proposed_content, str
        ):
            raise ProposalStoreError("invalid replace proposal content")

    elif operation == "delete":
        if not isinstance(base_content, str) or proposed_content is not None:
            raise ProposalStoreError("invalid delete proposal content")

    if result.get("test_status") not in ("passed", "failed", "not_run"):
        raise ProposalStoreError("workflow result has an invalid test status")

    for field in ("test_summary", "review"):
        if not isinstance(result.get(field), str):
            raise ProposalStoreError(
                f"workflow result must contain a string {field}"
            )


def save_task_proposal(
    connection: sqlite3.Connection,
    *,
    task_id: str,
    result: Dict[str, Any],
) -> None:
    """
    Save a workflow result for an existing task.

    The caller must use a transaction with foreign keys enabled and verify
    that the result belongs to the task's repository. Duplicate task results
    are rejected by SQLite; this function does not overwrite them.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise ProposalStoreError("task_id must be a non-empty string")

    _validate_result(result)

    try:
        encoded = json.dumps(result, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ProposalStoreError("workflow result is not JSON serializable") from exc

    initialize_proposal_storage(connection)

    connection.execute(
        """
        INSERT INTO task_proposals (task_id, result_json)
        VALUES (?, ?)
        """,
        (task_id, encoded),
    )


def get_task_proposal(
    connection: sqlite3.Connection,
    *,
    task_id: str,
) -> Optional[Dict[str, Any]]:
    """
    Return the stored result, or None when no result exists.

    The caller should separately check that the task exists.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise ProposalStoreError("task_id must be a non-empty string")

    initialize_proposal_storage(connection)

    row = connection.execute(
        """
        SELECT result_json
        FROM task_proposals
        WHERE task_id = ?
        """,
        (task_id,),
    ).fetchone()

    if row is None:
        return None

    try:
        result = json.loads(row[0])
    except (json.JSONDecodeError, TypeError) as exc:
        raise ProposalStoreError("stored proposal is invalid JSON") from exc

    _validate_result(result)
    return result


def build_patch_response(result: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build data compatible with the existing PatchResponse schema.

    The status is `proposed`, not `awaiting_approval`: approval and rejection
    endpoints are not implemented yet.

    The diff is for human review. It is not used to apply changes and is not
    a byte-exact representation of all line-ending differences.
    """
    _validate_result(result)

    proposal = result["proposal"]
    path = proposal["path"]
    operation = proposal["operation"]

    base_content = proposal.get("base_content")
    proposed_content = proposal.get("proposed_content")

    before = base_content if base_content is not None else ""
    after = proposed_content if proposed_content is not None else ""

    from_file = "/dev/null" if operation == "create" else f"a/{path}"
    to_file = "/dev/null" if operation == "delete" else f"b/{path}"

    diff_lines = difflib.unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile=from_file,
        tofile=to_file,
        lineterm="",
    )

    diff = "\n".join(diff_lines)

    # splitlines() deliberately makes the display readable, but can hide
    # changes involving only line endings or a final newline.
    if not diff and before != after:
        diff = (
            "The file changed only in line endings or final newline; "
            "this display does not show the byte-level difference."
        )

    return {
        "status": "proposed",
        "files": [{"path": path, "diff": diff}],
        "test_results": {
            "status": result["test_status"],
            "summary": result["test_summary"],
            "logs": None,
        },
        "review_findings": [result["review"]] if result["review"] else [],
    }