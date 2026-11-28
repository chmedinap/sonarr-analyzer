import re

import streamlit as st

from sonarr_analyzer.ui.components import fmt_datetime, page_header
from sonarr_analyzer.ui.resources import get_user_manager
from sonarr_analyzer.ui.session import current_user

DEVICE_WIDTHS = [3, 2, 2, 1.2]


def _literal(text: str) -> str:
    """Escape Markdown: device names come from API clients, never render them as links."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~$])", r"\\\1", text)


def render() -> None:
    user = current_user()
    user_mgr = get_user_manager()
    full = user_mgr.get_user(user["id"]) or {}
    page_header(
        "My profile",
        f"Signed in as **{user['username']}** · member since "
        f"{fmt_datetime(full.get('created_at'))[:11]} · last login "
        f"{fmt_datetime(full.get('last_login'))}",
    )
    _change_password(user)
    _mobile_devices(user)


def _change_password(user) -> None:
    user_mgr = get_user_manager()
    form_col, _ = st.columns([2, 3])
    with form_col, st.form("change_password", border=True):
        st.subheader("Change password", anchor=False)
        current_pw = st.text_input("Current password", type="password", key="cp_current")
        new_pw = st.text_input(
            "New password", type="password", key="cp_new", help="At least 8 characters"
        )
        confirm_pw = st.text_input("Confirm new password", type="password", key="cp_confirm")
        submitted = st.form_submit_button("Update password", type="primary")

    if not submitted:
        return
    if not current_pw or not new_pw or not confirm_pw:
        st.error("Please fill in all fields")
    elif new_pw != confirm_pw:
        st.error("New passwords do not match")
    elif not user_mgr.verify_password(user["id"], current_pw):
        st.error("Current password is incorrect")
    else:
        ok, msg = user_mgr.update_password(user["id"], new_pw)
        (st.success if ok else st.error)("Password updated" if ok else msg)


def _mobile_devices(user) -> None:
    user_mgr = get_user_manager()
    st.subheader("Mobile devices", anchor=False)
    st.caption(
        "Phones signed in to the mobile apps. Revoking a device signs it out on its next "
        "request; changing your password signs out all of them."
    )
    flash = st.session_state.pop("profile_flash", None)
    if flash:
        st.success(flash)

    devices = user_mgr.list_api_tokens(user["id"])
    if not devices:
        st.caption("No devices yet.")
        return
    with st.container(border=True):
        for col, label in zip(st.columns(DEVICE_WIDTHS), ["Device", "Added", "Last used", ""]):
            col.caption(f"**{label}**")
        for device in devices:
            cols = st.columns(DEVICE_WIDTHS, vertical_alignment="center")
            cols[0].markdown(f"**{_literal(device['device_name'])}**")
            cols[1].caption(fmt_datetime(device["created_at"]))
            cols[2].caption(
                fmt_datetime(device["last_used_at"]) if device["last_used_at"] else "Never"
            )
            if cols[3].button("Revoke", type="tertiary", key=f"revoke_token_{device['id']}"):
                if user_mgr.revoke_api_token(user["id"], device["id"]):
                    st.session_state["profile_flash"] = (
                        f"{_literal(device['device_name'])} signed out"
                    )
                st.rerun()
