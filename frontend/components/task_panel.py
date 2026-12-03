import streamlit as st

from frontend.services.api_client import APIClient, APIClientError
from frontend.state import select_task


TASK_TYPES = {
    "Bug fix": "BUG_FIX",
    "File improvement": "FILE_IMPROVEMENT",
    "Feature implementation": "FEATURE_IMPLEMENTATION",
    "Code refactor": "CODE_REFACTOR",
    "Code optimization": "CODE_OPTIMIZATION",
}


def render_task_panel(api: APIClient) -> None:
    """Create an engineering task for the selected repository."""
    st.subheader("AI engineering task")

    repository_id = st.session_state.get("repo_id")

    if not repository_id:
        st.info("Connect a repository before starting a task.")
        return

    selected_file = st.session_state.get("selected_file")

    with st.form("create_task_form"):
        description = st.text_area(
            "Describe the task",
            placeholder="Example: Fix the error handling in this function.",
            height=140,
        )

        task_label = st.selectbox(
            "Task type",
            options=list(TASK_TYPES.keys()),
        )

        use_selected_file = st.checkbox(
            "Use the selected file as the target",
            value=bool(selected_file),
            disabled=not bool(selected_file),
        )

        if selected_file:
            st.caption(f"Selected file: `{selected_file}`")

        submitted = st.form_submit_button(
            "Start task",
            type="primary",
        )

    if not submitted:
        return

    description = description.strip()

    if not description:
        st.error("Please describe the engineering task.")
        return

    target_files = (
        [str(selected_file)]
        if use_selected_file and selected_file
        else []
    )

    try:
        with st.spinner("Creating the task..."):
            task = api.create_task(
                repository_id=str(repository_id),
                description=description,
                task_type=TASK_TYPES[task_label],
                target_files=target_files,
            )

        task_id = task.get("id")

        if not task_id:
            st.error("The backend did not return a task ID.")
            return

        select_task(str(task_id))
        st.rerun()

    except APIClientError as exc:
        st.error(str(exc))