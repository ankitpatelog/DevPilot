import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from backend.agents import repository_workflow
from backend.agents.repository_workflow import (
    ProposalFormatError,
    run_repository_workflow,
)
from backend.agents.workflow import WorkflowAgents


def proposal_json(content="print('new')\n"):
    return json.dumps(
        {
            "operation": "replace",
            "path": "app.py",
            "reason": "Update the file",
            "content": content,
        }
    )


@pytest.fixture
def setup_dependencies(monkeypatch):
    """
    Mock the database/context boundary and proposal tool.

    These tests exercise the graph integration, but not real SQLite
    ingestion or the real proposal-tool implementation.
    """
    calls = {
        "ready": [],
        "index_checks": 0,
        "context": [],
        "registrations": [],
        "proposals": [],
    }

    @contextmanager
    def fake_database_connection():
        yield object()

    def fake_ready(repository_id):
        calls["ready"].append(repository_id)
        return {"id": repository_id, "status": "ready"}

    def fake_index_check(connection, repository):
        calls["index_checks"] += 1

    def fake_build_context(connection, **kwargs):
        calls["context"].append(kwargs)
        return SimpleNamespace(
            repository_text="Indexed content of app.py",
            warnings=["Context is an indexed snapshot."],
        )

    def fake_register_file_tools(registry, *, repository_id):
        calls["registrations"].append(repository_id)

        def propose_file_change(operation, path, reason, content=None):
            calls["proposals"].append(
                {
                    "operation": operation,
                    "path": path,
                    "reason": reason,
                    "content": content,
                }
            )

            if path != "app.py":
                raise ValueError("path is not present in the index")

            return {
                "repository_id": repository_id,
                "status": "proposed",
                "operation": operation,
                "path": path,
                "reason": reason,
                "base_content": "print('old')\n",
                "base_sha256": "base-hash",
                "proposed_content": content,
                "proposed_sha256": "proposed-hash",
                "warnings": ["Not applied."],
            }

        registry.register(
            name="propose_file_change",
            function=propose_file_change,
            allowed_agents={"coder"},
        )

    monkeypatch.setattr(
        repository_workflow,
        "database_connection",
        fake_database_connection,
    )
    monkeypatch.setattr(
        repository_workflow,
        "_get_ready_repository",
        fake_ready,
    )
    monkeypatch.setattr(
        repository_workflow,
        "_require_current_index",
        fake_index_check,
    )
    monkeypatch.setattr(
        repository_workflow,
        "build_context",
        fake_build_context,
    )
    monkeypatch.setattr(
        repository_workflow,
        "register_file_tools",
        fake_register_file_tools,
    )

    return calls


def make_agents(
    *,
    coder_response=None,
    debugger_response=None,
    tester=None,
):
    if coder_response is None:
        coder_response = proposal_json()

    if debugger_response is None:
        debugger_response = proposal_json("print('fixed')\n")

    if tester is None:
        tester = lambda state: {
            "passed": True,
            "summary": "Mock test passed.",
        }

    return WorkflowAgents(
        repository_analyst=lambda state: "Analysis",
        researcher=lambda state: "Research",
        planner=lambda state: "Plan",
        coder=lambda state: coder_response,
        tester=tester,
        debugger=lambda state: debugger_response,
        reviewer=lambda state: "Human approval is required.",
    )


def run(agents, **kwargs):
    return run_repository_workflow(
        repository_id="repo-a",
        commit_sha="commit-a",
        task="Update app.py",
        target_file="app.py",
        agents=agents,
        **kwargs,
    )


def test_builds_context_and_validates_proposal(setup_dependencies):
    result = run(make_agents())

    assert setup_dependencies["ready"] == ["repo-a"]
    assert setup_dependencies["index_checks"] == 1
    assert setup_dependencies["registrations"] == ["repo-a"]

    assert setup_dependencies["context"][0]["repository_id"] == "repo-a"
    assert setup_dependencies["context"][0]["commit_sha"] == "commit-a"
    assert setup_dependencies["context"][0]["target_file"] == "app.py"

    assert result["proposal"]["repository_id"] == "repo-a"
    assert result["proposal"]["path"] == "app.py"
    assert result["proposal"]["proposed_content"] == "print('new')\n"
    assert result["tests_passed"] is True
    assert result["context_warnings"] == ["Context is an indexed snapshot."]


def test_tester_receives_validated_proposal(setup_dependencies):
    received = []

    def tester(state):
        received.append(json.loads(state["proposal"]))
        return {"passed": True, "summary": "Mock test passed."}

    run(make_agents(tester=tester))

    assert received[0]["repository_id"] == "repo-a"
    assert received[0]["base_content"] == "print('old')\n"


def test_debugger_proposal_is_validated_again(setup_dependencies):
    tester_calls = []

    def tester(state):
        tester_calls.append(json.loads(state["proposal"]))

        if len(tester_calls) == 1:
            return {"passed": False, "summary": "Mock test failed."}

        return {"passed": True, "summary": "Mock retry passed."}

    result = run(make_agents(tester=tester), max_debug_attempts=1)

    assert len(setup_dependencies["proposals"]) == 2
    assert result["debug_attempts"] == 1
    assert result["proposal"]["proposed_content"] == "print('fixed')\n"


@pytest.mark.parametrize(
    "response",
    [
        "",
        "not JSON",
        "```json\n{}\n```",
        "[]",
        '{"operation": "replace"}',
    ],
)
def test_rejects_invalid_model_proposal(setup_dependencies, response):
    with pytest.raises(ProposalFormatError):
        run(make_agents(coder_response=response))


def test_rejects_extra_model_fields(setup_dependencies):
    response = json.dumps(
        {
            "operation": "replace",
            "path": "app.py",
            "reason": "Update",
            "content": "new",
            "repository_id": "another-repository",
        }
    )

    with pytest.raises(ProposalFormatError, match="exactly"):
        run(make_agents(coder_response=response))


def test_proposal_tool_failure_stops_workflow(setup_dependencies):
    response = json.dumps(
        {
            "operation": "replace",
            "path": "missing.py",
            "reason": "Update",
            "content": "new",
        }
    )

    with pytest.raises(ValueError, match="not present"):
        run(make_agents(coder_response=response))


def test_context_failure_stops_before_agents(
    setup_dependencies,
    monkeypatch,
):
    def fail_context(connection, **kwargs):
        raise RuntimeError("index commit mismatch")

    monkeypatch.setattr(
        repository_workflow,
        "build_context",
        fail_context,
    )

    with pytest.raises(RuntimeError, match="index commit mismatch"):
        run(make_agents())

    assert setup_dependencies["registrations"] == []


def test_coder_receives_required_format(setup_dependencies):
    received_plans = []

    def coder(state):
        received_plans.append(state["plan"])
        return proposal_json()

    agents = make_agents()
    agents = WorkflowAgents(
        repository_analyst=agents.repository_analyst,
        researcher=agents.researcher,
        planner=agents.planner,
        coder=coder,
        tester=agents.tester,
        debugger=agents.debugger,
        reviewer=agents.reviewer,
    )

    run(agents)

    assert "Return ONLY one JSON object" in received_plans[0]