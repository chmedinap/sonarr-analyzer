import streamlit as st

from sonarr_analyzer.ui.resources import get_user_manager
from sonarr_analyzer.ui.session import current_user


def render() -> None:
    st.title("👤 My Profile")
    user = current_user()
    user_mgr = get_user_manager()

    st.markdown(f"**Username:** {user['username']}")
    full = user_mgr.get_user(user["id"])
    if full:
        st.markdown(f"**Member since:** {full['created_at'][:10]}")
        last = full.get("last_login")
        st.markdown(f"**Last login:** {last[:16] if last else 'N/A'}")

    st.markdown("---")
    st.subheader("🔒 Change Password")

    current_pw = st.text_input("Current password", type="password", key="cp_current")
    new_pw = st.text_input(
        "New password", type="password", key="cp_new", help="Minimum 8 characters"
    )
    confirm_pw = st.text_input("Confirm new password", type="password", key="cp_confirm")

    if not st.button("Update Password", type="primary"):
        return
    if not current_pw or not new_pw or not confirm_pw:
        st.error("Please fill in all fields")
    elif new_pw != confirm_pw:
        st.error("New passwords do not match")
    else:
        if not user_mgr.verify_password(user["id"], current_pw):
            st.error("Current password is incorrect")
            return
        ok2, msg2 = user_mgr.update_password(user["id"], new_pw)
        if ok2:
            st.success("✅ Password updated successfully!")
        else:
            st.error(f"Failed: {msg2}")
