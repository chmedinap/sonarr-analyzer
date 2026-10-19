import time

import streamlit as st

from sonarr_analyzer import __version__
from sonarr_analyzer.ui.resources import get_user_manager
from sonarr_analyzer.ui.session import login


def render_first_run() -> None:
    st.title(f"🚀 Welcome to Sonarr Analyzer v{__version__}")
    st.markdown(
        "### First Time Setup\nNo user account exists yet. Please create the first account."
    )
    st.markdown("---")
    st.markdown("### Create Account")
    col1, col2 = st.columns(2)
    with col1:
        username = st.text_input("Username", placeholder="admin")
    with col2:
        password = st.text_input("Password", type="password")
    password_confirm = st.text_input("Confirm Password", type="password")
    if st.button("Create Account", type="primary"):
        if not username or not password:
            st.error("Please fill in all fields")
        elif password != password_confirm:
            st.error("Passwords do not match")
        else:
            ok, msg = get_user_manager().create_user(username, password)
            if ok:
                st.success("✅ Account created! Please login.")
                time.sleep(2)
                st.rerun()
            else:
                st.error(f"Failed: {msg}")


def render_login() -> None:
    st.title("🔐 Login to Sonarr Analyzer")
    username = st.text_input("Username")
    password = st.text_input("Password", type="password")
    if st.button("Login", type="primary"):
        if not username or not password:
            st.error("Please enter both username and password")
            return
        ok, user, msg = get_user_manager().authenticate(username, password)
        if not ok:
            st.error(f"Login failed: {msg}")
            return
        login(user)
        st.success(f"✅ Welcome back, {user['username']}!")
        time.sleep(1)
        st.rerun()
