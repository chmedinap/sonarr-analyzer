from datetime import datetime
from typing import Dict

import streamlit as st

from sonarr_analyzer.auth import LOCKOUT_MINUTES, MAX_FAILED_ATTEMPTS
from sonarr_analyzer.ui.components import fmt_datetime, literal, page_header
from sonarr_analyzer.ui.resources import get_history_db, get_token_manager, get_user_manager
from sonarr_analyzer.ui.session import current_user

WIDTHS = [2.4, 1.4, 1.4, 1.6, 3.2]


def _flash(kind: str, text: str) -> None:
    st.session_state["users_flash"] = (kind, text)


def _locked_minutes(user: Dict) -> int:
    locked_until = user.get("locked_until")
    if not locked_until:
        return 0
    remaining = (datetime.fromisoformat(locked_until) - datetime.now()).total_seconds()
    return int(remaining // 60) + 1 if remaining > 0 else 0


def delete_user_and_data(user_id: int, include_history: bool):
    """Delete the account, its saved Sonarr credentials and schedules (and history)."""
    ok, msg = get_user_manager().delete_user(user_id)
    if ok:
        get_token_manager().delete_user_tokens(user_id)
        get_history_db().delete_user_data(user_id, include_history)
    return ok, msg


@st.dialog("Add user")
def _add_dialog() -> None:
    with st.form("add_user", border=False):
        username = st.text_input("Username", help="At least 3 characters")
        password = st.text_input("Password", type="password", help="At least 8 characters")
        submitted = st.form_submit_button("Add user", type="primary")
    if submitted:
        ok, msg = get_user_manager().create_user(username, password)
        if ok:
            _flash("success", msg)
            st.rerun()
        st.error(msg)


@st.dialog("Reset password")
def _reset_dialog(user: Dict) -> None:
    st.caption(f"New password for **{literal(user['username'])}**. This also unlocks the account.")
    with st.form("reset_password", border=False):
        password = st.text_input("New password", type="password", key=f"reset_pw_{user['id']}")
        submitted = st.form_submit_button("Reset password", type="primary")
    if submitted:
        ok, msg = get_user_manager().update_password(user["id"], password)
        if ok:
            _flash("success", f"Password reset for {literal(user['username'])}")
            st.rerun()
        st.error(msg)


@st.dialog("Delete user")
def _delete_dialog(user: Dict) -> None:
    st.markdown(f"Delete **{literal(user['username'])}**, their Sonarr instances and schedules?")
    keep = st.checkbox("Keep their analysis history", value=False, key=f"keep_hist_{user['id']}")
    left, right = st.columns(2)
    if left.button(
        "Delete",
        type="primary",
        icon=":material/delete:",
        width="stretch",
        key=f"confirm_del_{user['id']}",
    ):
        ok, msg = delete_user_and_data(user["id"], include_history=not keep)
        if ok:
            _flash("success", f"Deleted {literal(user['username'])}")
            st.rerun()
        st.error(msg)
    if right.button("Cancel", width="stretch", key=f"cancel_del_{user['id']}"):
        st.rerun()


def _status(user: Dict):
    if not user["is_active"]:
        return "Disabled", "gray"
    minutes = _locked_minutes(user)
    if minutes:
        return f"Locked · {minutes} min", "orange"
    return "Active", "green"


def render() -> None:
    me = current_user()
    user_mgr = get_user_manager()
    actions = page_header("Users", "Everyone manages their own instances, history and schedules.")
    if actions.button("Add user", type="primary", icon=":material/person_add:"):
        _add_dialog()

    flash = st.session_state.pop("users_flash", None)
    if flash:
        getattr(st, flash[0])(flash[1])

    with st.container(border=True):
        for col, label in zip(
            st.columns(WIDTHS), ["User", "Status", "Created", "Last login", "Actions"]
        ):
            col.caption(f"**{label}**")
        for user in user_mgr.list_users():
            uid = user["id"]
            own = uid == me["id"]
            cols = st.columns(WIDTHS, vertical_alignment="center")
            with cols[0].container(horizontal=True, vertical_alignment="center"):
                st.badge(user["username"][:1].upper(), color="primary")
                st.markdown(f"**{literal(user['username'])}**" + (" :gray[(you)]" if own else ""))
            label, color = _status(user)
            with cols[1]:
                st.badge(label, color=color)
            cols[2].caption(fmt_datetime(user["created_at"]))
            cols[3].caption(fmt_datetime(user["last_login"]) if user["last_login"] else "Never")
            if own:
                cols[4].caption("Change your password in My profile")
                continue
            with cols[4].container(horizontal=True, vertical_alignment="center"):
                if st.button("Reset password", type="tertiary", key=f"reset_user_{uid}"):
                    _reset_dialog(user)
                toggle = "Disable" if user["is_active"] else "Enable"
                if st.button(toggle, type="tertiary", key=f"toggle_user_{uid}"):
                    ok, msg = user_mgr.set_active(uid, not user["is_active"])
                    _flash("success" if ok else "error", msg)
                    st.rerun()
                if st.button(
                    "",
                    icon=":material/delete:",
                    type="tertiary",
                    key=f"del_user_{uid}",
                    help="Delete user",
                ):
                    _delete_dialog(user)

    st.caption(
        f"Accounts lock for {LOCKOUT_MINUTES} minutes after {MAX_FAILED_ATTEMPTS} failed logins — "
        "resetting the password unlocks them. Deleting a user removes their instances and "
        "schedules; history can be kept."
    )
