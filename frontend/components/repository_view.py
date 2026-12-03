import streamlit as st

from frontend.services.api_client import APIClient, APIClientError
from frontend.state import select_repository


ACTIVE_REPOSITORY_STATUSES = {
    "pending",
    "cloning",
    "scanning",
    "indexing",
    "processing",
}


def render_repository_connection(api: APIClient) -> None:
    """Display the repository connection form."""
    st.subheader("Connect a repository")

    with st.form("connect_repository_form"):
        repository_url = st.text_input(
            "Public GitHub repository URL",
            placeholder="https://github.com/username/repository",
            help="Only public GitHub repositories are supported.",
        )

        submitted = st.form_submit_button(
            "Connect and Analyze",
            type="primary",
        )

    if not submitted:
        return

    repository_url = repository_url.strip()

    if not repository_url:
        st.error("Please enter a GitHub repository URL.")
        return

    try:
        with st.spinner("Connecting to the repository..."):
            repository = api.connect_repository(repository_url)

        repository_id = repository.get("id")

        if not repository_id:
            st.error("The backend did not return a repository ID.")
            return

        select_repository(str(repository_id), repository_url)
        st.rerun()

    except APIClientError as exc:
        st.error(str(exc))


@st.fragment(run_every="3s")
def render_repository_status(api: APIClient) -> None:
    """
    Poll and display the selected repository's status.

    The backend is responsible for the actual ingestion and indexing work.
    """
    repository_id = st.session_state.get("repo_id")

    if not repository_id:
        return

    try:
        repository = api.get_repository(str(repository_id))
    except APIClientError as exc:
        st.error(f"Could not load repository details: {exc}")
        return

    status = str(repository.get("status", "unknown")).lower()
    name = repository.get("name") or repository_id
    url = repository.get("url") or st.session_state.get("repo_url", "")
    commit_sha = repository.get("commit_sha")

    st.subheader("Repository")

    st.write(f"**Name:** {name}")
    st.write(f"**Status:** {status.replace('_', ' ').title()}")

    if url:
        st.write(f"**URL:** {url}")

    if commit_sha:
        st.write(f"**Commit:** `{commit_sha}`")

    if status in ACTIVE_REPOSITORY_STATUSES:
        st.info("Repository analysis is in progress.")
    elif status in {"ready", "completed"}:
        st.success("Repository is ready to explore.")
    elif status in {"failed", "error"}:
        error_message = repository.get("error") or "Repository analysis failed."
        st.error(str(error_message))
    else:
        st.caption("Waiting for a recognized repository status.")

    metadata = repository.get("project_metadata")

    if isinstance(metadata, dict) and metadata:
        with st.expander("Project information"):
            languages = metadata.get("languages", [])
            frameworks = metadata.get("frameworks", [])
            test_frameworks = metadata.get("test_frameworks", [])

            st.write("**Languages:**", ", ".join(languages) or "Not detected")
            st.write("**Frameworks:**", ", ".join(frameworks) or "Not detected")
            st.write(
                "**Test frameworks:**",
                ", ".join(test_frameworks) or "Not detected",
            )

            if metadata.get("total_files") is not None:
                st.write("**Files:**", metadata["total_files"])