"""
Connect the multi-agent workflow to indexed context and proposal validation.

This module does not persist proposals, run Docker, or modify repository files.

Repository identity and commit must be supplied by trusted backend code.
Model-generated content remains untrusted, even after proposal validation.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from backend.agents.workflow import (
    AgentState,
    WorkflowAgents,
    run_multi_agent_workflow,
)
from backend.api.intelligence_routes import (
    _get_ready_repository,
    _require_current_index,
)
from backend.context.context_builder import build_context
from backend.database.connection import database_connection
from backend.tools.file_tools import register_file_tools
from backend.tools.registry import ToolRegistry


MAX_MODEL_RESPONSE_CHARS = 1_100_000

PROPOSAL_FORMAT_INSTRUCTION = """
Return ONLY one JSON object, with no Markdown fences or extra text.

Use exactly these keys:
{
  "operation": "create" or "replace" or "delete",
  "path": "repository-relative/path",
  "reason": "short explanation",
  "content": "complete file content, or null for delete"
}

For create or replace, content must be the complete proposed file text.
For delete, content must be null.
Propose exactly one file. Do not claim the change has been applied.
If you cannot safely propose a change from the supplied context, return
an explanation instead; the workflow will stop rather than invent a change.
""".strip()


class ProposalFormatError(ValueError):
    """The agent did not return a proposal in the required format."""


def _parse_proposal_response(response: str) -> Dict[str, Any]:
    """
    Parse untrusted model output.

    Detailed path, operation and content validation is performed by the
    existing repository-bound proposal tool.
    """
    if not isinstance(response, str) or not response.strip():
        raise ProposalFormatError("agent returned an empty proposal")

    if len(response) > MAX_MODEL_RESPONSE_CHARS:
        raise ProposalFormatError("agent proposal response is too large")

    try:
        proposal = json.loads(response)
    except json.JSONDecodeError as exc:
        raise ProposalFormatError(
            "agent must return a JSON proposal without Markdown fences"
        ) from exc

    if not isinstance(proposal, dict):
        raise ProposalFormatError("proposal must be a JSON object")

    expected_keys = {"operation", "path", "reason", "content"}

    if set(proposal) != expected_keys:
        raise ProposalFormatError(
            "proposal must contain exactly operation, path, reason and content"
        )

    return proposal


def _validate_proposal(
    registry: ToolRegistry,
    response: str,
) -> Dict[str, Any]:
    """
    Submit model-generated arguments to the repository-bound proposal tool.

    The trusted controller supplies agent_name. The model cannot choose the
    repository ID or registry identity.
    """
    arguments = _parse_proposal_response(response)

    return registry.invoke(
        agent_name="coder",
        tool_name="propose_file_change",
        arguments=arguments,
    )


def _with_validated_proposals(
    agents: WorkflowAgents,
    registry: ToolRegistry,
) -> WorkflowAgents:
    """
    Wrap coder and debugger outputs with proposal-tool validation.

    The debugger is an LLM role, but it does not receive direct tool access.
    The trusted controller submits its revised proposal under the coder tool
    permission after parsing it.
    """

    def coder(state: AgentState) -> str:
        agent_state = dict(state)
        agent_state["plan"] = (
            f"{state['plan']}\n\n"
            f"Required proposal format:\n{PROPOSAL_FORMAT_INSTRUCTION}"
        )

        raw_response = agents.coder(agent_state)
        proposal = _validate_proposal(registry, raw_response)

        return json.dumps(proposal, ensure_ascii=False)

    def debugger(state: AgentState) -> str:
        agent_state = dict(state)
        agent_state["test_summary"] = (
            f"{state['test_summary']}\n\n"
            f"Required revised proposal format:\n"
            f"{PROPOSAL_FORMAT_INSTRUCTION}"
        )

        raw_response = agents.debugger(agent_state)
        proposal = _validate_proposal(registry, raw_response)

        return json.dumps(proposal, ensure_ascii=False)

    return WorkflowAgents(
        repository_analyst=agents.repository_analyst,
        researcher=agents.researcher,
        planner=agents.planner,
        coder=coder,
        tester=agents.tester,
        debugger=debugger,
        reviewer=agents.reviewer,
    )


def run_repository_workflow(
    *,
    repository_id: str,
    commit_sha: str,
    task: str,
    agents: WorkflowAgents,
    target_file: Optional[str] = None,
    max_debug_attempts: int = 1,
) -> Dict[str, Any]:
    """
    Build indexed context and run the multi-agent workflow.

    `commit_sha` must identify the intended indexed snapshot. A matching
    indexed commit does not prove that the live workspace is unchanged.

    The supplied tester is trusted application code. It must not report tests
    as passed unless they actually passed. This function does not implement
    testing itself.

    Returns a validated in-memory proposal and workflow output. It does not
    persist or apply the proposal.
    """
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise ValueError("repository_id must be a non-empty string")

    if not isinstance(commit_sha, str) or not commit_sha.strip():
        raise ValueError("commit_sha must be a non-empty string")

    if not isinstance(task, str) or not task.strip():
        raise ValueError("task must be a non-empty string")

    if not isinstance(agents, WorkflowAgents):
        raise ValueError("agents must be a WorkflowAgents instance")

    repository_id = repository_id.strip()
    commit_sha = commit_sha.strip()

    repository = _get_ready_repository(repository_id)

    with database_connection() as connection:
        _require_current_index(connection, repository)

        context = build_context(
            connection,
            repository_id=repository_id,
            commit_sha=commit_sha,
            task=task,
            target_file=target_file,
        )

    registry = ToolRegistry()
    register_file_tools(registry, repository_id=repository_id)

    wrapped_agents = _with_validated_proposals(agents, registry)

    state = run_multi_agent_workflow(
        agents=wrapped_agents,
        task=task,
        repository_context=context.repository_text,
        max_debug_attempts=max_debug_attempts,
    )

    # The wrapped coder/debugger always put a tool-produced JSON object here.
    proposal = json.loads(state["proposal"])

    return {
        "repository_id": repository_id,
        "indexed_commit": commit_sha,
        "proposal": proposal,
        "analysis": state["analysis"],
        "research": state["research"],
        "plan": state["plan"],
        "test_summary": state["test_summary"],
        "test_status": state["test_status"],
        "tests_passed": state["tests_passed"],
        "debug_attempts": state["debug_attempts"],
        "review": state["review"],
        "context_warnings": context.warnings,
    }