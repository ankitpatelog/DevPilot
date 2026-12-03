import pytest

from backend.agents.workflow import (
    WorkflowAgents,
    run_multi_agent_workflow,
)


def make_agents(tester, calls):
    def debugger(state):
        calls.append("debugger")
        return "Revised proposal"

    def reviewer(state):
        calls.append("reviewer")
        return f"Review: tests were {state['test_status']}."

    return WorkflowAgents(
        repository_analyst=lambda state: "Analysis",
        researcher=lambda state: "Research",
        planner=lambda state: "Plan",
        coder=lambda state: "Proposal",
        tester=tester,
        debugger=debugger,
        reviewer=reviewer,
    )


def run(agents, max_debug_attempts=1):
    return run_multi_agent_workflow(
        agents=agents,
        task="Update the project",
        repository_context="Indexed repository context",
        max_debug_attempts=max_debug_attempts,
    )


def test_not_run_does_not_trigger_debugger():
    calls = []

    agents = make_agents(
        tester=lambda state: {
            "status": "not_run",
            "summary": "Docker is unavailable.",
        },
        calls=calls,
    )

    result = run(agents)

    assert result["test_status"] == "not_run"
    assert result["tests_passed"] is None
    assert result["test_summary"] == "Docker is unavailable."
    assert result["debug_attempts"] == 0
    assert calls == ["reviewer"]


def test_passed_status():
    calls = []

    agents = make_agents(
        tester=lambda state: {
            "status": "passed",
            "summary": "Tests passed.",
        },
        calls=calls,
    )

    result = run(agents)

    assert result["test_status"] == "passed"
    assert result["tests_passed"] is True
    assert calls == ["reviewer"]


def test_failed_status_triggers_debugger():
    calls = []
    test_calls = []

    def tester(state):
        test_calls.append(state["proposal"])

        if len(test_calls) == 1:
            return {
                "status": "failed",
                "summary": "First test failed.",
            }

        return {
            "status": "passed",
            "summary": "Retry passed.",
        }

    result = run(make_agents(tester=tester, calls=calls))

    assert test_calls == ["Proposal", "Revised proposal"]
    assert calls == ["debugger", "reviewer"]
    assert result["test_status"] == "passed"
    assert result["debug_attempts"] == 1


def test_existing_boolean_tester_remains_supported():
    calls = []

    agents = make_agents(
        tester=lambda state: {
            "passed": True,
            "summary": "Existing tester passed.",
        },
        calls=calls,
    )

    result = run(agents)

    assert result["test_status"] == "passed"
    assert result["tests_passed"] is True


def test_rejects_conflicting_status_and_boolean():
    calls = []

    agents = make_agents(
        tester=lambda state: {
            "status": "not_run",
            "passed": True,
            "summary": "Conflicting result.",
        },
        calls=calls,
    )

    with pytest.raises(ValueError, match="conflict"):
        run(agents)


@pytest.mark.parametrize("status", ["unknown", "", None, True])
def test_rejects_invalid_status(status):
    calls = []

    agents = make_agents(
        tester=lambda state: {
            "status": status,
            "summary": "Invalid status.",
        },
        calls=calls,
    )

    with pytest.raises(ValueError, match="status"):
        run(agents)