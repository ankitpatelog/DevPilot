import sys
from pathlib import Path

import streamlit as st


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from frontend.components.agent_activity import render_agent_activity
from frontend.components.code_viewer import render_code_viewer
from frontend.components.diff_viewer import render_diff_viewer
from frontend.components.file_explorer import render_file_explorer
from frontend.components.plan_viewer import render_plan_viewer
from frontend.components.repository_view import (
    render_repository_connection,
    render_repository_status,
)
from frontend.components.task_panel import render_task_panel
from frontend.services.api_client import APIClient, APIClientError
from frontend.state import initialize_session_state


st.set_page_config(
    page_title="CodePilot AI",
    page_icon="🤖",
    layout="wide",
)


def render_backend_health(api: APIClient) -> None:
    """Show backend health in the sidebar."""
    st.sidebar.subheader("Backend connection")

    try:
        result = api.health()
        status = str(result.get("status", "unknown"))

        if status.lower() in {"healthy", "ok"}:
            st.sidebar.success(f"Connected: {status}")
        else:
            st.sidebar.warning(f"Backend status: {status}")

    except APIClientError as exc:
        st.sidebar.error(str(exc))


def main() -> None:
    initialize_session_state()
    api = APIClient()

    st.title("🤖 DevPilot AI")
    st.caption("Your AI Software Engineering Team")

    st.write(
        "Connect a public GitHub repository, explore its files, "
        "and start an engineering task."
    )

    render_backend_health(api)
    render_repository_connection(api)

    if st.session_state.get("repo_id"):
        render_repository_status(api)

    st.divider()

    explorer_column, content_column = st.columns([1, 2])

    with explorer_column:
        render_file_explorer(api)

    with content_column:
        render_code_viewer(api)

    st.divider()

    render_task_panel(api)

    st.divider()

    activity_tab, plan_tab, diff_tab = st.tabs(
        ["Agent activity", "Implementation plan", "Proposed changes"]
    )

    with activity_tab:
        render_agent_activity(api)

    with plan_tab:
        render_plan_viewer(api)

    with diff_tab:
        render_diff_viewer(api)


if __name__ == "__main__":
    main()
