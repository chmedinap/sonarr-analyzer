import streamlit as st

from sonarr_analyzer.ui.components import fmt_datetime, page_header
from sonarr_analyzer.ui.resources import get_user_manager
from sonarr_analyzer.ui.session import current_user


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
