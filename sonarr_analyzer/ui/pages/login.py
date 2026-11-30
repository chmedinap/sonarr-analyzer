import streamlit as st

from sonarr_analyzer import __version__
from sonarr_analyzer.auth import LOCKOUT_MINUTES, MAX_FAILED_ATTEMPTS
from sonarr_analyzer.ui.components import LOGO
from sonarr_analyzer.ui.resources import get_user_manager
from sonarr_analyzer.ui.session import login


def _brand(subtitle: str) -> None:
    with st.container(horizontal_alignment="center"):
        st.image(str(LOGO), width=56)
    st.title("Sonarr Analyzer", text_alignment="center", anchor=False)
    st.caption(subtitle, text_alignment="center")


def _centered():
    return st.columns([1, 1.2, 1])[1]


def render_first_run() -> None:
    with _centered():
        st.space("large")
        _brand("Create the first account")
        with st.form("first_run", border=True):
            username = st.text_input("Username", placeholder="admin")
            password = st.text_input("Password", type="password", help="At least 8 characters")
            confirm = st.text_input("Confirm password", type="password")
            submitted = st.form_submit_button("Create account", type="primary", width="stretch")
        if submitted:
            if not username or not password:
                st.error("Please fill in all fields")
            elif password != confirm:
                st.error("Passwords do not match")
            else:
                ok, msg = get_user_manager().create_user(username, password)
                if ok:
                    st.rerun()
                st.error(msg)
        st.caption(f"`v{__version__}`", text_alignment="center")


def render_login() -> None:
    with _centered():
        st.space("large")
        _brand("Sign in to analyse your library")
        with st.form("login", border=True):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            if not username or not password:
                st.error("Please enter both username and password")
            else:
                ok, user, msg = get_user_manager().authenticate(username, password)
                if ok:
                    login(user)
                    st.rerun()
                st.error(msg)
        st.caption(
            f"Accounts lock for {LOCKOUT_MINUTES} minutes after {MAX_FAILED_ATTEMPTS} failed "
            "attempts. Another user can reset your password to unlock it.",
            text_alignment="center",
        )
        st.caption(f"`v{__version__}`", text_alignment="center")
