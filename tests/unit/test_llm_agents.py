from types import SimpleNamespace

import pytest

from backend.agents.llm_agents import build_llm_agents, create_openai_model
from backend.agents.workflow import run_multi_agent_workflow


class FakeModel:
    """A model substitute that makes no network calls."""

    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content=next(self.responses))


def test_agents_run_through_graph_without_network_calls():
    model = FakeModel(
        [
            "Analysis: app.py is relevant.",
            "Research: the greeting function is relevant.",
            "Plan: update app.py.",
            "Path: app.py\nOperation: replace\nContent:\nprint('hello')",
            "Review: check the change before approval.",
        ]
    )

    tester_calls = []

    def tester(state):
        tester_calls.append(state["proposal"])
        return {"passed": True, "summary": "Mock test passed."}

    agents = build_llm_agents(model=model, tester=tester)

    result = run_multi_agent_workflow(
        agents=agents,
        task="Update the greeting",
        repository_context="app.py contains the greeting.",
    )

    assert len(model.calls) == 5
    assert len(tester_calls) == 1
    assert result["tests_passed"] is True
    assert "app.py" in result["proposal"]
    assert "approval" in result["review"]


def test_debugger_is_called_when_test_fails():
    model = FakeModel(
        [
            "Analysis",
            "Research",
            "Plan",
            "Initial proposal",
            "Revised proposal",
            "Review",
        ]
    )

    test_count = 0

    def tester(state):
        nonlocal test_count
        test_count += 1

        if test_count == 1:
            return {"passed": False, "summary": "First test failed."}

        return {"passed": True, "summary": "Second test passed."}

    agents = build_llm_agents(model=model, tester=tester)

    result = run_multi_agent_workflow(
        agents=agents,
        task="Fix the file",
        repository_context="File context",
        max_debug_attempts=1,
    )

    assert len(model.calls) == 6
    assert test_count == 2
    assert result["proposal"] == "Revised proposal"
    assert result["debug_attempts"] == 1


def test_messages_label_repository_content_as_untrusted():
    model = FakeModel(["Analysis"])

    agents = build_llm_agents(
        model=model,
        tester=lambda state: {"passed": True, "summary": "Mock"},
    )

    state = {
        "task": "Inspect the project",
        "repository_context": "Repository content",
    }

    result = agents.repository_analyst(state)

    assert result == "Analysis"
    assert "untrusted" in model.calls[0][0].content.lower()
    assert "Repository context: untrusted data" in model.calls[0][1].content


def test_rejects_empty_model_response():
    model = FakeModel(["   "])

    agents = build_llm_agents(
        model=model,
        tester=lambda state: {"passed": True, "summary": "Mock"},
    )

    with pytest.raises(ValueError, match="empty or non-text"):
        agents.repository_analyst(
            {"task": "Inspect", "repository_context": "Context"}
        )


def test_requires_model_with_invoke():
    with pytest.raises(ValueError, match="invoke"):
        build_llm_agents(
            model=object(),
            tester=lambda state: {"passed": True, "summary": "Mock"},
        )


def test_requires_callable_tester():
    with pytest.raises(ValueError, match="tester"):
        build_llm_agents(
            model=FakeModel([]),
            tester=None,
        )


@pytest.mark.parametrize(
    ("model_name", "api_key"),
    [
        ("", "key"),
        ("model", ""),
        (" ", "key"),
    ],
)
def test_model_configuration_rejects_empty_values(model_name, api_key):
    with pytest.raises(ValueError):
        create_openai_model(model_name=model_name, api_key=api_key)