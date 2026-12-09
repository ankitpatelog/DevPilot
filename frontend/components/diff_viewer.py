import streamlit as st

from frontend.services.api_client import APIClient, APIClientError


@st.fragment(run_every="5s")
def render_diff_viewer(api: APIClient) -> None:
    """Show the proposed diff, test result, review, and rejection option."""
    st.subheader("Proposed changes")

    task_id = st.session_state.get("task_id")

    if not task_id:
        st.info("A proposed patch will appear here after a task runs.")
        return

    try:
        diff_data = api.get_task_diff(str(task_id))
    except APIClientError as exc:
        st.warning(f"Could not load the diff: {exc}")
        return

    if not isinstance(diff_data, dict):
        st.error("The backend returned an invalid diff response.")
        return

    status = str(diff_data.get("status", "pending")).lower()
    files = diff_data.get("files") or []
    test_results = diff_data.get("test_results") or {}
    review_findings = diff_data.get("review_findings") or []

    st.write(f"**Patch status:** {status.replace('_', ' ').title()}")

    if not files:
        st.caption("No proposed file changes are available yet.")
    else:
        for file_patch in files:
            if not isinstance(file_patch, dict):
                continue

            path = file_patch.get("path", "Unknown file")
            diff = file_patch.get("diff", "")

            st.markdown(f"**`{path}`**")

            if diff:
                st.code(str(diff), language="diff")
            else:
                st.caption(
                    "No textual diff is available for this change."
                )

    if isinstance(test_results, dict) and test_results:
        st.markdown("**Test results**")
        st.write("Status:", test_results.get("status", "unknown"))

        summary = test_results.get("summary")
        if summary:
            st.write(summary)

        logs = test_results.get("logs")
        if logs:
            with st.expander("Test logs"):
                st.code(str(logs), language="text")

    if review_findings:
        st.markdown("**Review findings**")

        for finding in review_findings:
            st.write(f"- {finding}")

    if status == "rejected":
        st.info("This proposal was rejected. No files were changed.")
        return

    if status != "proposed" or not files:
        return

        st.warning(
        "Review the diff and test result carefully. Approval currently "
        "supports replacing one existing file only."
    )

    approve_column, reject_column = st.columns(2)

    with approve_column:
        if st.button(
            "Approve changes",
            key=f"approve:{task_id}",
            type="primary",
            use_container_width=True,
        ):
            try:
                result = api.approve_task(str(task_id))
                st.success(result.get("message", "Approval completed."))
                st.rerun()
            except APIClientError as exc:
                st.error(f"Could not approve changes: {exc}")

    with reject_column:
        if st.button(
            "Reject changes",
            key=f"reject:{task_id}",
            use_container_width=True,
        ):
            try:
                api.reject_task(str(task_id))
                st.rerun()
            except APIClientError as exc:
                st.error(f"Could not reject changes: {exc}")

    if st.button(
        "Reject changes",
        key=f"reject:{task_id}",
        use_container_width=True,
    ):
        try:
            api.reject_task(str(task_id))
            st.rerun()
        except APIClientError as exc:
            st.error(f"Could not reject changes: {exc}")