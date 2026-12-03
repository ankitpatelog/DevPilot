import pytest

from backend.agents.workflow import (
    WorkflowAgents,
    run_multi_agent_workflow,
)


def make_agents(calls, *, tester):
    def analyst(state):
        calls.append("repository_analyst")
        assert state["task"] == "Fix the greeting"
        assert state["repository_context"] == "Existing repository context"
        return "The greeting is in app.py."

    def researcher(state):
        calls.append("researcher")
        assert state["analysis"]
        return "Relevant code identified."

    def planner(state):
        calls.append("planner")
        assert state["research"]
        return "Update the greeting."

    def coder(state):
        calls.append("coder")
        assert state["plan"]
        return "Initial proposal"

    def debugger(state):
        calls.append("debugger")
        assert state["test_summary"]
        return "Revised proposal"

    def reviewer(state):
        calls.append("reviewer")
        assert state["proposal"]
        return "Review complete; user approval is required."

    return WorkflowAgents(
        repository_analyst=analyst,
        researcher=researcher,
        planner=planner,
        coder=coder,
        tester=tester,
        debugger=debugger,
        reviewer=reviewer,
    )


def run(agents, *, max_debug_attempts=1):
    return run_multi_agent_workflow(
        agents=agents,
        task="Fix the greeting",
        repository_context="Existing repository context",
        max_debug_attempts=max_debug_attempts,
    )


def test_successful_flow_skips_debugger():
    calls = []

    def tester(state):
        calls.append("tester")
        assert state["proposal"] == "Initial proposal"
        return {"passed": True, "summary": "Tests passed."}

    result = run(make_agents(calls, tester=tester))

    assert calls == [
        "repository_analyst",
        "researcher",
        "planner",
        "coder",
        "tester",
        "reviewer",
    ]
    assert result["tests_passed"] is True
    assert result["debug_attempts"] == 0
    assert result["review"] == "Review complete; user approval is required."


def test_debugger_revises_failed_proposal_then_tester_runs_again():
    calls = []

    def tester(state):
        calls.append("tester")

        if state["proposal"] == "Initial proposal":
            return {"passed": False, "summary": "Test failed."}

        return {"passed": True, "summary": "Tests passed after revision."}

    result = run(make_agents(calls, tester=tester))

    assert calls == [
        "repository_analyst",
        "researcher",
        "planner",
        "coder",
        "tester",
        "debugger",
        "tester",
        "reviewer",
    ]
    assert result["proposal"] == "Revised proposal"
    assert result["tests_passed"] is True
    assert result["debug_attempts"] == 1


def test_failed_tests_are_reviewed_after_retry_limit():
    calls = []

    def tester(state):
        calls.append("tester")
        return {"passed": False, "summary": "Tests still fail."}

    result = run(make_agents(calls, tester=tester), max_debug_attempts=1)

    assert calls.count("tester") == 2
    assert calls.count("debugger") == 1
    assert calls[-1] == "reviewer"
    assert result["tests_passed"] is False
    assert result["debug_attempts"] == 1


def test_zero_retries_goes_directly_to_reviewer():
    calls = []

    def tester(state):
        calls.append("tester")
        return {"passed": False, "summary": "Test failed."}

    result = run(make_agents(calls, tester=tester), max_debug_attempts=0)

    assert "debugger" not in calls
    assert calls[-1] == "reviewer"
    assert result["tests_passed"] is False


def test_rejects_invalid_tester_result():
    calls = []

    def tester(state):
        return {"passed": "yes", "summary": "Invalid result"}

    with pytest.raises(ValueError, match="boolean"):
        run(make_agents(calls, tester=tester))


def test_rejects_empty_agent_output():
    calls = []
    agents = make_agents(
        calls,
        tester=lambda state: {"passed": True, "summary": "Passed"},
    )

    broken_agents = WorkflowAgents(
        repository_analyst=lambda state: "",
        researcher=agents.researcher,
        planner=agents.planner,
        coder=agents.coder,
        tester=agents.tester,
        debugger=agents.debugger,
        reviewer=agents.reviewer,
    )

    with pytest.raises(ValueError, match="repository_analyst"):
        run(broken_agents)


@pytest.mark.parametrize("value", [-1, 4, True, "1"])
def test_rejects_invalid_retry_limits(value):
    agents = make_agents(
        [],
        tester=lambda state: {"passed": True, "summary": "Passed"},
    )

    with pytest.raises(ValueError, match="max_debug_attempts"):
        run(agents, max_debug_attempts=value)


def test_rejects_empty_task():
    agents = make_agents(
        [],
        tester=lambda state: {"passed": True, "summary": "Passed"},
    )

    with pytest.raises(ValueError, match="task"):
        run_multi_agent_workflow(
            agents=agents,
            task=" ",
            repository_context="context",
        )