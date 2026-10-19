"""
Helpers around st.session_state: login state, the active Sonarr instance and the
results of the last analysis shown in this browser session.
"""

from typing import Dict, Optional

import streamlit as st

from sonarr_analyzer.ui.resources import get_token_manager, get_user_manager

# Everything derived from a specific user + instance. Cleared whenever either changes.
RESULT_KEYS = ("analysis_df", "episodefile_df", "stats", "analysis_date", "sidebar_delta")


def is_logged_in() -> bool:
    return bool(st.session_state.get("logged_in")) and st.session_state.get("user") is not None


def current_user() -> Dict:
    return st.session_state.user


def current_instance() -> str:
    return st.session_state.get("current_instance", "default")


def clear_results() -> None:
    for key in RESULT_KEYS:
        st.session_state.pop(key, None)


def login(user: Dict) -> None:
    st.session_state.clear()
    st.session_state.logged_in = True
    st.session_state.user = user
    instances = get_token_manager().list_instances(user["id"])
    if instances:
        activate_instance(instances[0]["instance_name"])


def logout() -> None:
    st.session_state.clear()
    st.rerun()


def refresh_user() -> bool:
    """
    Re-read the logged-in user from the database. Ends the session if the account was
    deleted or deactivated since login. Returns True if the session is still valid.
    """
    user: Optional[Dict] = get_user_manager().get_user(current_user()["id"])
    if user is None or not user["is_active"]:
        st.session_state.clear()
        return False
    st.session_state.user = {"id": user["id"], "username": user["username"]}
    return True


def _set_instance(name: str, sonarr_url: str, api_key: str) -> None:
    previous = (
        st.session_state.get("current_instance"),
        st.session_state.get("current_sonarr_url"),
    )
    if (name, sonarr_url) != previous:
        clear_results()
    st.session_state.current_instance = name
    st.session_state.current_sonarr_url = sonarr_url
    st.session_state.current_api_key = api_key


def activate_instance(name: str) -> bool:
    """Load saved credentials for `name` and make it the active instance."""
    ok, data, _ = get_token_manager().load_token(current_user()["id"], name)
    if ok:
        _set_instance(name, data["sonarr_url"], data["api_token"])
    return ok


def use_unsaved_instance(name: str, sonarr_url: str, api_key: str) -> None:
    _set_instance(name, sonarr_url, api_key)


def deactivate_instance() -> None:
    clear_results()
    for key in ("current_sonarr_url", "current_api_key", "current_instance"):
        st.session_state.pop(key, None)
