import streamlit as st

from frontend.services.api_client import APIClient, APIClientError


MAX_DISPLAYED_EVENTS = 200


@st.fragment(run_every="2s")
def render_agent_activity(api: APIClient) -> None:
    """Poll and display task events without rerunning the entire page."""
    st.subheader("Agent activity")

    task_id = st.session_state.get("task_id")

    if not task_id:
        st.info("Start a task to see agent activity.")
        return

    try:
        task = api.get_task(str(task_id))

        response = api.get_task_events(
            str(task_id),
            after=int(st.session_state.get("last_event_id", 0)),
        )

    except APIClientError as exc:
        st.warning(f"Could not load task activity: {exc}")
        return

    events = response.get("events", [])

    if not isinstance(events, list):
        st.error("The backend returned an invalid event list.")
        return

    existing_events = st.session_state.get("task_events", [])
    last_event_id = int(st.session_state.get("last_event_id", 0))

    for event in events:
        if not isinstance(event, dict):
            continue

        event_id = event.get("id")

        # Event IDs must be monotonically increasing integers.
        if isinstance(event_id, int) and event_id > last_event_id:
            existing_events.append(event)
            last_event_id = event_id

    st.session_state["task_events"] = existing_events[-MAX_DISPLAYED_EVENTS:]
    st.session_state["last_event_id"] = last_event_id

    status = str(task.get("status", "unknown"))
    current_agent = task.get("current_agent")

    st.write(f"**Task ID:** `{task_id}`")
    st.write(f"**Status:** {status.replace('_', ' ').title()}")

    if current_agent:
        st.write(f"**Active agent:** {current_agent}")

    task_error = task.get("error")

    if task_error:
        st.error(str(task_error))

    st.markdown("**Recent events**")

    stored_events = st.session_state["task_events"]

    if not stored_events:
        st.caption("No activity has been reported yet.")
        return

    for event in reversed(stored_events):
        timestamp = event.get("timestamp", "")
        agent = event.get("agent") or event.get("stage") or "System"
        message = event.get("message", "")
        level = str(event.get("level", "info")).lower()

        prefix = f"`{timestamp}` " if timestamp else ""
        text = f"{prefix}**{agent}:** {message}"

        if level == "error":
            st.error(text)
        elif level == "warning":
            st.warning(text)
        else:
            st.markdown(text)