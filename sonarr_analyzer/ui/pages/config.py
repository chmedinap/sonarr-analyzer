import streamlit as st

from sonarr_analyzer.sonarr_client import SonarrClient, SonarrError
from sonarr_analyzer.ui.components import fmt_datetime, page_header
from sonarr_analyzer.ui.resources import get_history_db, get_token_manager
from sonarr_analyzer.ui.session import (
    activate_instance,
    current_instance,
    current_user,
    deactivate_instance,
    use_unsaved_instance,
)

WIDTHS = [1.6, 2.6, 1.1, 1.2, 1.5, 2.4]
STATUS_BADGES = {
    "connected": ("Connected", "green"),
    "unreachable": ("Unreachable", "red"),
}


def _test_connection(sonarr_url: str, api_key: str):
    try:
        with SonarrClient(sonarr_url, api_key) as client:
            return client.test_connection()
    except SonarrError as e:
        return False, str(e)


def _flash(kind: str, text: str) -> None:
    st.session_state["instances_flash"] = (kind, text)


def _test_saved(user_id: int, name: str) -> None:
    tm = get_token_manager()
    ok, creds, msg = tm.load_token(user_id, name)
    if not ok:
        _flash("error", msg)
        return
    ok, msg = _test_connection(creds["sonarr_url"], creds["api_token"])
    tm.record_status(user_id, name, ok, msg)
    _flash("success" if ok else "error", f"{name}: {msg}")


@st.dialog("Edit instance")
def _edit_dialog(user_id: int, name: str, url: str) -> None:
    st.caption(f"Instance `{name}`")
    with st.form("edit_instance", border=False):
        new_url = st.text_input("Sonarr URL", value=url)
        new_key = st.text_input(
            "API key", type="password", placeholder="Leave empty to keep the current key"
        )
        save = st.form_submit_button("Save", type="primary")
    if save:
        tm = get_token_manager()
        key = new_key
        if not key:
            ok, creds, msg = tm.load_token(user_id, name)
            if not ok:
                st.error(msg)
                return
            key = creds["api_token"]
        ok, msg = tm.save_token(user_id, new_url, key, name)
        if not ok:
            st.error(msg)
            return
        if name == current_instance():
            activate_instance(name)
        _flash("success", msg)
        st.rerun()


def delete_instance(user_id: int, name: str) -> None:
    """Delete an instance's credentials and its schedule (history is kept)."""
    get_token_manager().delete_token(user_id, name)
    get_history_db().delete_schedule(user_id, name)
    if name == current_instance():
        deactivate_instance()


@st.dialog("Delete instance")
def _delete_dialog(user_id: int, name: str) -> None:
    st.markdown(f"Delete the saved credentials of `{name}`?")
    st.caption(
        "Its schedule is deleted too. Its analysis history is kept and reappears if you "
        "add the instance again."
    )
    left, right = st.columns(2)
    if left.button("Delete", type="primary", icon=":material/delete:", width="stretch"):
        delete_instance(user_id, name)
        _flash("success", f"Instance '{name}' deleted")
        st.rerun()
    if right.button("Cancel", width="stretch"):
        st.rerun()


def _instances_table(user_id: int) -> None:
    tm = get_token_manager()
    db = get_history_db()
    instances = tm.list_instances(user_id)
    if not instances:
        st.info("No instances yet. Add your first Sonarr server below.")
        return

    with st.container(border=True):
        for col, label in zip(
            st.columns(WIDTHS), ["Name", "URL", "API key", "Status", "Last analysis", "Actions"]
        ):
            col.caption(f"**{label}**")
        for inst in instances:
            name = inst["instance_name"]
            active = name == current_instance() and bool(st.session_state.get("current_sonarr_url"))
            ok, creds, _ = tm.load_token(user_id, name)
            last4 = creds["api_token"][-4:] if ok else "????"
            dates = db.get_analysis_dates(user_id, name)
            cols = st.columns(WIDTHS, vertical_alignment="center")
            with cols[0].container(horizontal=True, vertical_alignment="center"):
                st.markdown(f"**{name}**")
                if active:
                    st.badge("Active", color="blue")
            cols[1].markdown(f"`{inst['sonarr_url']}`")
            cols[2].markdown(f"`••••{last4}`")
            label, color = STATUS_BADGES.get(inst.get("last_status"), ("Not tested", "gray"))
            with cols[3]:
                st.badge(label, color=color, help=inst.get("last_status_message") or None)
            cols[4].caption(fmt_datetime(dates[0]) if dates else "Never")
            with cols[5].container(horizontal=True, vertical_alignment="center"):
                if not active and st.button("Set active", type="tertiary", key=f"act_{name}"):
                    activate_instance(name)
                    st.rerun()
                if st.button("Test", type="tertiary", key=f"test_{name}"):
                    with st.spinner("Testing…"):
                        _test_saved(user_id, name)
                    st.rerun()
                if st.button(
                    "",
                    icon=":material/edit:",
                    type="tertiary",
                    key=f"edit_{name}",
                    help="Edit URL or API key",
                ):
                    _edit_dialog(user_id, name, inst["sonarr_url"])
                if st.button(
                    "", icon=":material/delete:", type="tertiary", key=f"del_{name}", help="Delete"
                ):
                    _delete_dialog(user_id, name)


def _add_form(user_id: int) -> None:
    form_col, _ = st.columns([3, 2])
    with form_col, st.form("add_instance", border=True):
        st.subheader("Add instance", anchor=False)
        name = st.text_input("Name", placeholder="e.g. anime")
        url = st.text_input("Sonarr URL", placeholder="http://192.168.1.10:8989")
        api_key = st.text_input(
            "API key", type="password", placeholder="Settings → General → Security"
        )
        with st.container(horizontal=True, vertical_alignment="center"):
            save = st.form_submit_button("Save instance", type="primary")
            test = st.form_submit_button("Test connection")
            unsaved = st.form_submit_button("Use without saving", type="tertiary")
            st.caption(":material/lock: Encrypted at rest (Fernet)")

    if not (save or test or unsaved):
        return
    if not url or not api_key or (save and not name):
        st.error("Please fill in the name, URL and API key")
        return
    if test:
        with st.spinner("Testing…"):
            ok, msg = _test_connection(url, api_key)
        (st.success if ok else st.error)(msg)
    elif unsaved:
        use_unsaved_instance(name or "default", url, api_key)
        st.success("Configuration set for this session only")
    else:
        ok, msg = get_token_manager().save_token(user_id, url, api_key, name)
        if not ok:
            st.error(msg)
            return
        activate_instance(name)
        _flash("success", msg)
        st.rerun()


def render() -> None:
    user_id = current_user()["id"]
    page_header(
        "Instances", "Sonarr servers you analyse. History and schedules are kept per instance."
    )
    flash = st.session_state.pop("instances_flash", None)
    if flash:
        getattr(st, flash[0])(flash[1])
    _instances_table(user_id)
    _add_form(user_id)
