import streamlit as st

from sonarr_analyzer.analysis import MODE_FAST, MODE_FULL
from sonarr_analyzer.ui.resources import get_history_db, get_scheduler, get_token_manager
from sonarr_analyzer.ui.session import current_instance, current_user

FREQUENCIES = [1, 6, 12, 24, 48, 72, 168]
MODE_LABELS = {
    MODE_FULL: "Full (codec, MB/minute, re-encode estimates)",
    MODE_FAST: "Fast (totals only, one request)",
}


def _format_hours(h: int) -> str:
    return f"{h}h" if h < 24 else f"{h // 24}d"


def render() -> None:
    st.title("⏰ Scheduled Analysis")
    st.markdown(
        "Scheduled analyses run in the background while the app is running, "
        "whether or not anyone has it open."
    )

    user_id = current_user()["id"]
    db = get_history_db()
    scheduler = get_scheduler()

    schedules = db.list_schedules(user_id)
    if schedules:
        st.subheader("Schedules")
        for sched in schedules:
            iname = sched["instance_name"]
            enabled = bool(sched.get("enabled", 1))
            status = sched.get("last_status")
            badge = {"ok": "✅", "error": "❌"}.get(status, "")
            mode = sched.get("mode") or MODE_FULL
            title = (
                f"{'🟢' if enabled else '⏸️'} **{iname}** — every "
                f"{_format_hours(sched['frequency_hours'])} · {mode} {badge}"
            )
            with st.expander(title):
                last = sched.get("last_run") or "Never"
                next_r = sched.get("next_run") if enabled else "Paused"
                st.write(f"**Last run:** {str(last)[:16]}  |  **Next run:** {str(next_r)[:16]}")
                if status == "error" and sched.get("last_error"):
                    st.error(f"Last run failed: {sched['last_error']}")

                dc1, dc2, dc3 = st.columns(3)
                with dc1:
                    if st.button("▶️ Run Now", key=f"run_now_{iname}"):
                        with st.spinner(f"Running analysis for {iname}..."):
                            ok, msg = scheduler.run_one(user_id, iname)
                        if ok:
                            if iname == current_instance():
                                st.session_state.pop("sidebar_delta", None)
                            st.rerun()
                        st.error(msg)
                with dc2:
                    label = "⏸️ Pause" if enabled else "▶️ Resume"
                    if st.button(label, key=f"toggle_sched_{iname}"):
                        db.set_schedule_enabled(user_id, iname, not enabled)
                        st.rerun()
                with dc3:
                    if st.button("🗑️ Delete", key=f"del_sched_{iname}"):
                        db.delete_schedule(user_id, iname)
                        st.rerun()
    else:
        st.info("No schedules configured yet.")

    st.markdown("---")
    st.subheader("➕ Create / Update Schedule")
    instances = get_token_manager().list_instances(user_id)
    if not instances:
        st.warning("No instances configured. Add a Sonarr instance in **🔑 Configuration** first.")
        return

    inst_names = [i["instance_name"] for i in instances]
    sched_instance = st.selectbox("Instance", inst_names, key="sched_inst")
    freq_hours = st.selectbox(
        "Run every",
        FREQUENCIES,
        index=FREQUENCIES.index(24),
        format_func=_format_hours,
        key="sched_freq",
    )
    sched_mode = st.radio(
        "Analysis mode",
        list(MODE_LABELS),
        format_func=MODE_LABELS.get,
        key="sched_mode",
        help="Fast mode suits frequent runs that only track storage growth.",
    )
    if st.button("💾 Save Schedule", type="primary", key="save_schedule"):
        ok, msg = db.save_schedule(user_id, sched_instance, freq_hours, sched_mode)
        if ok:
            st.rerun()
        st.error(msg)
