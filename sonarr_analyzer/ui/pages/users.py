from datetime import datetime
from typing import Dict

import streamlit as st

from sonarr_analyzer.ui.resources import get_history_db, get_token_manager, get_user_manager
from sonarr_analyzer.ui.session import current_user


def _show_result(ok: bool, msg: str) -> None:
    if ok:
        st.rerun()
    st.error(msg)


def _is_locked(user: Dict) -> bool:
    locked_until = user.get("locked_until")
    return bool(locked_until) and datetime.fromisoformat(locked_until) > datetime.now()


def delete_user_and_data(user_id: int, include_history: bool):
    """Delete the account, its saved Sonarr credentials and schedules (and history)."""
    ok, msg = get_user_manager().delete_user(user_id)
    if ok:
        get_token_manager().delete_user_tokens(user_id)
        get_history_db().delete_user_data(user_id, include_history)
    return ok, msg


def render() -> None:
    st.title("👥 User Management")
    user_mgr = get_user_manager()
    me = current_user()

    st.markdown("### Create New User")
    col1, col2 = st.columns(2)
    with col1:
        new_username = st.text_input("Username", key="new_user_username")
    with col2:
        new_password = st.text_input("Password", type="password", key="new_user_password")

    if st.button("Create User", type="primary"):
        if not new_username or not new_password:
            st.error("Please fill in all fields")
        else:
            _show_result(*user_mgr.create_user(new_username, new_password))

    st.markdown("---")
    st.markdown("### Existing Users")
    for user in user_mgr.list_users():
        uid = user["id"]
        locked = _is_locked(user)
        status = ("" if user["is_active"] else " · 🔴 disabled") + (
            " · 🔒 locked" if locked else ""
        )
        with st.expander(f"👤 {user['username']}{status}"):
            c1, c2 = st.columns(2)
            with c1:
                st.write(f"**ID:** {uid}")
                st.write(f"**Created:** {user['created_at'][:10]}")
            with c2:
                last = user["last_login"]
                st.write(f"**Last Login:** {last[:16] if last else 'Never'}")
                st.write(f"**Active:** {'Yes' if user['is_active'] else 'No'}")
            if locked:
                st.warning(
                    f"Locked after repeated failed logins until {user['locked_until'][:16]}. "
                    "Resetting the password unlocks it."
                )

            if uid == me["id"]:
                st.info("Change your own password in 👤 My Profile")
                continue

            st.markdown("**Reset password**")
            r1, r2 = st.columns([3, 1])
            with r1:
                reset_pw = st.text_input(
                    "New password",
                    type="password",
                    key=f"reset_pw_{uid}",
                    label_visibility="collapsed",
                    placeholder="New password",
                )
            with r2:
                if st.button("🔑 Reset", key=f"reset_user_{uid}"):
                    if not reset_pw:
                        st.error("Enter a new password")
                    else:
                        _show_result(*user_mgr.update_password(uid, reset_pw))

            b1, b2 = st.columns(2)
            with b1:
                label = "⏸️ Disable" if user["is_active"] else "▶️ Enable"
                if st.button(label, key=f"toggle_user_{uid}"):
                    _show_result(*user_mgr.set_active(uid, not user["is_active"]))
            with b2:
                keep_history = st.checkbox(
                    "Keep their analysis history", value=False, key=f"keep_hist_{uid}"
                )
                if st.button("🗑️ Delete User", key=f"del_user_{uid}"):
                    if st.session_state.get("confirm_delete_user") == uid:
                        st.session_state.pop("confirm_delete_user", None)
                        _show_result(*delete_user_and_data(uid, not keep_history))
                    else:
                        st.session_state.confirm_delete_user = uid
                        st.warning(
                            f"Click again to delete **{user['username']}**, their Sonarr "
                            "instances and schedules"
                            + ("" if keep_history else ", and their analysis history")
                        )
