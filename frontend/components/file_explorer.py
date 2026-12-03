import streamlit as st

from frontend.services.api_client import APIClient, APIClientError


def parent_directory(path: str) -> str:
    """Return the parent of a repository-relative path."""
    normalized = path.strip("/")

    if not normalized or "/" not in normalized:
        return ""

    return normalized.rsplit("/", 1)[0]


def render_file_explorer(api: APIClient) -> None:
    """Browse one repository directory at a time."""
    st.subheader("Repository explorer")

    repository_id = st.session_state.get("repo_id")

    if not repository_id:
        st.info("Connect a repository to browse its files.")
        return

    current_path = st.session_state.get("explorer_path", "")

    st.caption(
        f"Current folder: `/{current_path}`"
        if current_path
        else "Current folder: `/`"
    )

    if current_path:
        if st.button("⬅ Parent folder", key="explorer_parent"):
            st.session_state["explorer_path"] = parent_directory(current_path)
            st.rerun()

    search_term = st.text_input(
        "Filter names in this folder",
        key="filename_search",
        placeholder="Search current folder",
    ).strip().lower()

    try:
        result = api.get_repository_tree(
            str(repository_id),
            path=current_path,
        )
    except APIClientError as exc:
        st.warning(f"Cannot load files yet: {exc}")
        return

    entries = result.get("entries", [])

    if not isinstance(entries, list):
        st.error("The backend returned an invalid directory listing.")
        return

    filtered_entries = [
        entry
        for entry in entries
        if isinstance(entry, dict)
        and search_term in str(entry.get("name", "")).lower()
    ]

    filtered_entries.sort(
        key=lambda entry: (
            entry.get("type") != "directory",
            str(entry.get("name", "")).lower(),
        )
    )

    if not filtered_entries:
        st.caption("No matching files or folders.")
        return

    for entry in filtered_entries:
        name = str(entry.get("name", ""))
        path = str(entry.get("path", ""))
        entry_type = entry.get("type")

        if not name or not path:
            continue

        if entry_type == "directory":
            if st.button(
                f"📁 {name}",
                key=f"dir:{path}",
                use_container_width=True,
            ):
                st.session_state["explorer_path"] = path
                st.rerun()

        elif entry_type == "file":
            selected = st.session_state.get("selected_file") == path
            label = f"📄 {name}" + (" ✓" if selected else "")

            if st.button(
                label,
                key=f"file:{path}",
                use_container_width=True,
            ):
                st.session_state["selected_file"] = path
                st.rerun()