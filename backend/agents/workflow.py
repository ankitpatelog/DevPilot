"""
Multi-agent LangGraph workflow.

This module coordinates agent functions but does not itself call an LLM,
execute tests, persist proposals, or modify a repository.

Agent functions must be supplied by trusted backend code. Repository content
and model output remain untrusted data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Optional, TypedDict

from langgraph.graph import END, START, StateGraph


class TestResult(TypedDict, total=False):
    """
    Tester result.

    Preferred format:
        {"status": "passed", "summary": "..."}
        {"status": "failed", "summary": "..."}
        {"status": "not_run", "summary": "..."}

    For compatibility, existing testers may return:
        {"passed": True, "summary": "..."}
        {"passed": False, "summary": "..."}
    """

    status: str
    passed: bool
    summary: str


class AgentState(TypedDict):
    task: str
    repository_context: str

    analysis: str
    research: str
    plan: str
    proposal: str

    test_summary: str
    test_status: str
    tests_passed: Optional[bool]

    review: str
    debug_attempts: int
    max_debug_attempts: int


TextAgent = Callable[[AgentState], str]
TesterAgent = Callable[[AgentState], TestResult]


@dataclass(frozen=True)
class WorkflowAgents:
    repository_analyst: TextAgent
    researcher: TextAgent
    planner: TextAgent
    coder: TextAgent
    tester: TesterAgent
    debugger: TextAgent
    reviewer: TextAgent


def _require_text(value: object, *, agent_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{agent_name} must return non-empty text")

    return value


def _normalize_test_result(result: object) -> Dict[str, object]:
    """
    Validate a tester result and normalize it to one of three statuses.

    A missing or malformed result is an error, not a passing test.
    """
    if not isinstance(result, dict):
        raise ValueError("tester must return a dictionary")

    summary = _require_text(
        result.get("summary"),
        agent_name="tester",
    )

    status = result.get("status")
    passed = result.get("passed")

    if "status" in result:
        if status not in ("passed", "failed", "not_run"):
            raise ValueError(
                "tester status must be passed, failed, or not_run"
            )

        # Reject conflicting information if both formats are supplied.
        if "passed" in result:
            if not isinstance(passed, bool):
                raise ValueError(
                    "tester passed value must be boolean when supplied"
                )

            if status == "not_run" or passed != (status == "passed"):
                raise ValueError("tester status and passed value conflict")

    else:
        # Compatibility with the existing tester interface.
        if not isinstance(passed, bool):
            raise ValueError(
                "tester result must contain a boolean passed value "
                "or a valid status"
            )

        status = "passed" if passed else "failed"

    if status == "not_run":
        tests_passed: Optional[bool] = None
    else:
        tests_passed = status == "passed"

    return {
        "test_status": status,
        "tests_passed": tests_passed,
        "test_summary": summary,
    }


def build_multi_agent_workflow(agents: WorkflowAgents):
    """
    Build and compile the seven-role workflow.

    Analyst -> Researcher -> Planner -> Coder -> Tester

    If tests fail and a retry is available:
        Tester -> Debugger -> Tester

    If tests pass, are not run, or retries are exhausted:
        Tester -> Reviewer -> End

    Review does not approve or apply a change.
    """
    if not isinstance(agents, WorkflowAgents):
        raise ValueError("agents must be a WorkflowAgents instance")

    for name in (
        "repository_analyst",
        "researcher",
        "planner",
        "coder",
        "tester",
        "debugger",
        "reviewer",
    ):
        if not callable(getattr(agents, name)):
            raise ValueError(f"{name} must be callable")

    def repository_analyst(state: AgentState) -> Dict[str, object]:
        result = agents.repository_analyst(dict(state))

        return {
            "analysis": _require_text(
                result,
                agent_name="repository_analyst",
            )
        }

    def researcher(state: AgentState) -> Dict[str, object]:
        result = agents.researcher(dict(state))

        return {
            "research": _require_text(
                result,
                agent_name="researcher",
            )
        }

    def planner(state: AgentState) -> Dict[str, object]:
        result = agents.planner(dict(state))

        return {
            "plan": _require_text(
                result,
                agent_name="planner",
            )
        }

    def coder(state: AgentState) -> Dict[str, object]:
        result = agents.coder(dict(state))

        return {
            "proposal": _require_text(
                result,
                agent_name="coder",
            )
        }

    def tester(state: AgentState) -> Dict[str, object]:
        result = agents.tester(dict(state))
        return _normalize_test_result(result)

    def debugger(state: AgentState) -> Dict[str, object]:
        result = agents.debugger(dict(state))

        return {
            "proposal": _require_text(
                result,
                agent_name="debugger",
            ),
            "debug_attempts": state["debug_attempts"] + 1,
        }

    def reviewer(state: AgentState) -> Dict[str, object]:
        result = agents.reviewer(dict(state))

        return {
            "review": _require_text(
                result,
                agent_name="reviewer",
            )
        }

    def route_after_test(state: AgentState) -> str:
        if (
            state["test_status"] == "failed"
            and state["debug_attempts"] < state["max_debug_attempts"]
        ):
            return "debugger"

        return "reviewer"

    graph = StateGraph(AgentState)

    graph.add_node("repository_analyst", repository_analyst)
    graph.add_node("researcher", researcher)
    graph.add_node("planner", planner)
    graph.add_node("coder", coder)
    graph.add_node("tester", tester)
    graph.add_node("debugger", debugger)
    graph.add_node("reviewer", reviewer)

    graph.add_edge(START, "repository_analyst")
    graph.add_edge("repository_analyst", "researcher")
    graph.add_edge("researcher", "planner")
    graph.add_edge("planner", "coder")
    graph.add_edge("coder", "tester")

    graph.add_conditional_edges(
        "tester",
        route_after_test,
        {
            "debugger": "debugger",
            "reviewer": "reviewer",
        },
    )

    graph.add_edge("debugger", "tester")
    graph.add_edge("reviewer", END)

    return graph.compile()


def run_multi_agent_workflow(
    *,
    agents: WorkflowAgents,
    task: str,
    repository_context: str,
    max_debug_attempts: int = 1,
) -> AgentState:
    """
    Run the workflow and return its final state.

    Proposals and reviews are untrusted outputs. This function does not apply
    changes or grant approval.
    """
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task must be non-empty text")

    if not isinstance(repository_context, str):
        raise ValueError("repository_context must be a string")

    if (
        isinstance(max_debug_attempts, bool)
        or not isinstance(max_debug_attempts, int)
        or not 0 <= max_debug_attempts <= 3
    ):
        raise ValueError(
            "max_debug_attempts must be an integer from 0 to 3"
        )

    initial_state: AgentState = {
        "task": task.strip(),
        "repository_context": repository_context,
        "analysis": "",
        "research": "",
        "plan": "",
        "proposal": "",
        "test_summary": "",
        "test_status": "not_run",
        "tests_passed": None,
        "review": "",
        "debug_attempts": 0,
        "max_debug_attempts": max_debug_attempts,
    }

    workflow = build_multi_agent_workflow(agents)

    return workflow.invoke(initial_state)