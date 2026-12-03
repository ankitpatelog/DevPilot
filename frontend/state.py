from typing import Any

import streamlit as st


DEFAULT_STATE: dict[str, Any] = {
    # Repository selection
    "repo_id": None,
    "repo_url": "",
    "selected_file": None,

    # Task selection
    "task_id": None,

    # Agent event polling
    "task_events": [],
    "last_event_id": 0,

    # File explorer
    "explorer_path": "",
    "filename_search": "",
}


def initialize_session_state() -> None:
    """
    Initialize frontend-only state.

    Durable repository and task data belongs in the backend database.
    Streamlit session state only tracks the current user's UI selections.
    """
    for key, value in DEFAULT_STATE.items():
        if key not in st.session_state:
            # Avoid sharing the same mutable list between sessions.
            st.session_state[key] = value.copy() if isinstance(value, list) else value


def select_repository(repository_id: str, repository_url: str) -> None:
    """Select a repository and reset state associated with the previous one."""
    st.session_state["repo_id"] = repository_id
    st.session_state["repo_url"] = repository_url
    st.session_state["selected_file"] = None
    st.session_state["explorer_path"] = ""
    st.session_state["filename_search"] = ""

    clear_task()


def select_task(task_id: str) -> None:
    """Select a task and reset its event history."""
    st.session_state["task_id"] = task_id
    st.session_state["task_events"] = []
    st.session_state["last_event_id"] = 0


def clear_task() -> None:
    """Clear the currently selected task and its event history."""
    st.session_state["task_id"] = None
    st.session_state["task_events"] = []
    st.session_state["last_event_id"] = 0