from typing import Dict

import pandas as pd
import streamlit as st

from sonarr_analyzer.analysis import MODE_FAST, MODE_FULL
from sonarr_analyzer.ui.components import fmt_hours, fmt_relative, page_header, schedule_status
from sonarr_analyzer.ui.resources import get_history_db, get_scheduler, get_token_manager
from sonarr_analyzer.ui.session import current_instance, current_user

FREQUENCIES = [1, 6, 12, 24, 48, 72, 168]
MODES = {"Full": MODE_FULL, "Fast": MODE_FAST}
STATUS_COLORS = {"Healthy": "green", "Failed": "red", "Paused": "gray", "Not run yet": "gray"}


def _flash(kind: str, text: str) -> None:
    st.session_state["scheduler_flash"] = (kind, text)


def _last_run(sched: Dict) -> str:
    if not sched.get("last_run"):
        return "Never"
    parts = [fmt_relative(sched["last_run"])]
    status = sched.get("last_status")
    if status:
        parts.append("success" if status == "ok" else "failed")
    duration = sched.get("last_duration_s")
    if duration is not None and not pd.isna(duration):
        parts.append(f"{duration:.0f} s")
    return " · ".join(parts)


def _save(user_id: int, name: str) -> None:
    """Persist the frequency / mode controls of one schedule card."""
    hours = st.session_state[f"freq_{name}"]
    mode = MODES[st.session_state[f"mode_{name}"]]
    ok, msg = get_history_db().save_schedule(user_id, name, hours, mode)
    _flash("success" if ok else "error", msg)


def _card(user_id: int, sched: Dict) -> None:
    db = get_history_db()
    name = sched["instance_name"]
    status = schedule_status(sched)
    enabled = bool(sched.get("enabled"))

    with st.container(border=True, gap="small"):
        head, actions = st.columns([3, 2], vertical_alignment="center")
        with head.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**`{name}`**")
            st.badge(status, color=STATUS_COLORS.get(status, "gray"))
        with actions.container(horizontal=True, horizontal_alignment="right"):
            if st.button("Run now", icon=":material/play_arrow:", key=f"run_{name}"):
                with st.spinner(f"Analysing {name}…"):
                    ok, msg = get_scheduler().run_one(user_id, name)
                if ok and name == current_instance():
                    st.session_state.pop("sidebar_delta", None)
                _flash("success" if ok else "error", f"{name}: {msg}")
                st.rerun()
            label, icon = (
                ("Pause", ":material/pause:")
                if enabled
                else (
                    "Resume",
                    ":material/play_circle:",
                )
            )
            if st.button(label, icon=icon, key=f"toggle_{name}"):
                db.set_schedule_enabled(user_id, name, not enabled)
                st.rerun()
            if st.button(
                "",
                icon=":material/delete:",
                type="tertiary",
                key=f"del_{name}",
                help="Delete schedule",
            ):
                db.delete_schedule(user_id, name)
                st.rerun()

        every, mode, nxt, last = st.columns([3.8, 1.5, 1.3, 2.0])
        with every:
            freq = int(sched["frequency_hours"])
            st.segmented_control(
                "Every",
                FREQUENCIES,
                default=freq if freq in FREQUENCIES else 24,
                format_func=fmt_hours,
                required=True,
                key=f"freq_{name}",
                on_change=_save,
                args=(user_id, name),
            )
        with mode:
            current = "Fast" if sched.get("mode") == MODE_FAST else "Full"
            st.segmented_control(
                "Mode",
                list(MODES),
                default=current,
                required=True,
                key=f"mode_{name}",
                on_change=_save,
                args=(user_id, name),
            )
        with nxt:
            st.caption("Next run")
            st.markdown(fmt_relative(sched.get("next_run")) if enabled else "Paused")
        with last:
            st.caption("Last run")
            st.markdown(_last_run(sched))

        if status == "Failed" and sched.get("last_error"):
            st.error(
                f"{sched['last_error']}. It will try again at the next run instead of "
                "retrying now.",
                icon=":material/error:",
            )


def _add_schedule(user_id: int, unscheduled) -> None:
    with st.container(border=True):
        st.subheader("Add schedule", anchor=False)
        c1, c2, c3, c4 = st.columns([2, 3.2, 1.4, 1.2], vertical_alignment="bottom")
        name = c1.selectbox("Instance", unscheduled, key="new_sched_instance")
        hours = c2.segmented_control(
            "Every",
            FREQUENCIES,
            default=24,
            format_func=fmt_hours,
            required=True,
            key="new_sched_freq",
        )
        mode = c3.segmented_control(
            "Mode", list(MODES), default="Full", required=True, key="new_sched_mode"
        )
        if c4.button("Add", type="primary", icon=":material/add:", key="save_schedule"):
            ok, msg = get_history_db().save_schedule(user_id, name, hours, MODES[mode])
            _flash("success" if ok else "error", msg)
            st.rerun()


def render() -> None:
    user_id = current_user()["id"]
    page_header(
        "Scheduler",
        "Analyses run in the background, even with the app closed. Results are saved to history.",
    )
    flash = st.session_state.pop("scheduler_flash", None)
    if flash:
        getattr(st, flash[0])(flash[1])

    schedules = get_history_db().list_schedules(user_id)
    for sched in schedules:
        _card(user_id, sched)

    instances = [i["instance_name"] for i in get_token_manager().list_instances(user_id)]
    scheduled = {s["instance_name"] for s in schedules}
    unscheduled = [i for i in instances if i not in scheduled]
    if not instances:
        st.info("Add a Sonarr instance first, then schedule its analyses here.")
    elif unscheduled:
        _add_schedule(user_id, unscheduled)
    elif not schedules:
        st.info("No schedules yet.")
