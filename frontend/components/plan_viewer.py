import streamlit as st

from frontend.services.api_client import APIClient, APIClientError


@st.fragment(run_every="5s")
def render_plan_viewer(api: APIClient) -> None:
    """Display the current task's plan when the backend provides one."""
    st.subheader("Implementation plan")

    task_id = st.session_state.get("task_id")

    if not task_id:
        st.info("A plan will appear after a task starts.")
        return

    try:
        task = api.get_task(str(task_id))
    except APIClientError as exc:
        st.warning(f"Could not load the plan: {exc}")
        return

    plan = task.get("plan")

    if not isinstance(plan, dict) or not plan:
        st.caption("The plan is not available yet.")
        return

    summary = plan.get("summary")

    if summary:
        st.write(summary)

    steps = plan.get("steps", [])

    if steps:
        st.markdown("**Steps**")

        for index, step in enumerate(steps, start=1):
            if isinstance(step, dict):
                description = step.get("description") or str(step)
            else:
                description = str(step)

            st.write(f"{index}. {description}")

    acceptance_criteria = plan.get("acceptance_criteria", [])

    if acceptance_criteria:
        st.markdown("**Acceptance criteria**")

        for criterion in acceptance_criteria:
            st.write(f"- {criterion}")

    risks = plan.get("risks", [])

    if risks:
        st.markdown("**Risks**")

        for risk in risks:
            st.write(f"- {risk}")