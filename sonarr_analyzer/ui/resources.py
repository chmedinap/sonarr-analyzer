"""
Process-wide singletons. Cached with st.cache_resource so they survive reruns and are
shared by every browser session, independent of st.session_state.
"""

import streamlit as st

from sonarr_analyzer import config
from sonarr_analyzer.auth import UserManager
from sonarr_analyzer.scheduler import Scheduler
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.storage import HistoryDatabase


@st.cache_resource
def get_user_manager() -> UserManager:
    return UserManager(config.users_db_path())


@st.cache_resource
def get_token_manager() -> TokenManager:
    return TokenManager(config.tokens_db_path(), config.master_key_path())


@st.cache_resource
def get_history_db() -> HistoryDatabase:
    return HistoryDatabase(config.history_db_path())


@st.cache_resource
def get_scheduler() -> Scheduler:
    """
    The scheduler used for "Run Now". Its background thread only starts when no
    dedicated scheduler process is configured (see `python -m sonarr_analyzer.scheduler`).
    """
    scheduler = Scheduler(
        get_history_db(),
        get_token_manager(),
        poll_seconds=config.scheduler_poll_seconds(),
        user_manager=get_user_manager(),
    )
    if config.in_app_scheduler_enabled():
        scheduler.start()
    return scheduler
