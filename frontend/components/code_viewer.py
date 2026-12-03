from pathlib import PurePosixPath

import streamlit as st

from frontend.services.api_client import APIClient, APIClientError


LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "jsx",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".html": "html",
    ".css": "css",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".sql": "sql",
    ".sh": "bash",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".cpp": "cpp",
}


def detect_display_language(path: str) -> str:
    """Choose a syntax-highlighting language from a file extension."""
    extension = PurePosixPath(path).suffix.lower()
    return LANGUAGE_BY_EXTENSION.get(extension, "text")


def render_code_viewer(api: APIClient) -> None:
    """Show a selected file as read-only source code."""
    st.subheader("Code viewer")

    repository_id = st.session_state.get("repo_id")
    selected_file = st.session_state.get("selected_file")

    if not repository_id or not selected_file:
        st.info("Select a file from the repository explorer.")
        return

    try:
        file_data = api.get_repository_file(
            str(repository_id),
            str(selected_file),
        )
    except APIClientError as exc:
        st.error(f"Could not read the selected file: {exc}")
        return

    content = file_data.get("content")

    if not isinstance(content, str):
        st.error("The backend did not return readable text content.")
        return

    path = str(file_data.get("path") or selected_file)
    language = file_data.get("language") or detect_display_language(path)

    st.caption(f"File: `{path}`")

    code_tab, metadata_tab = st.tabs(["Code", "Metadata"])

    with code_tab:
        st.code(
            content,
            language=str(language),
            line_numbers=True,
        )

    with metadata_tab:
        st.write("**Path:**", path)
        st.write("**Language:**", language)
        st.write("**Size:**", file_data.get("size_bytes", "Unknown"), "bytes")
        st.write("**Content hash:**", file_data.get("hash") or "Not available")