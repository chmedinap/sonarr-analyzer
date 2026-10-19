"""
Sonarr Analyzer
Analyzes average file size per episode for TV series managed by Sonarr.
Features: multi-instance, dashboard, episode breakdown, codec distribution,
          storage forecast, scheduled analysis, and user profile.
"""

import logging
import os
from typing import Callable, Dict

import streamlit as st

from sonarr_analyzer import __version__
from sonarr_analyzer.ui import session
from sonarr_analyzer.ui.pages import (
    analysis,
    config,
    dashboard,
    history,
    login,
    profile,
    scheduler,
    users,
)
from sonarr_analyzer.ui.resources import get_history_db, get_scheduler, get_user_manager

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

st.set_page_config(
    page_title="Sonarr Analyzer", page_icon="📊", layout="wide", initial_sidebar_state="expanded"
)

st.markdown(
    """
<style>
    div[data-testid="stMetricValue"] { font-size: 28px; }
</style>
""",
    unsafe_allow_html=True,
)

PAGES: Dict[str, Callable[[], None]] = {
    "🏠 Dashboard": dashboard.render,
    "🔍 Analysis": analysis.render,
    "📈 Historical Data": history.render,
    "🔑 Configuration": config.render,
    "👤 My Profile": profile.render,
    "👥 User Management": users.render,
    "⏰ Scheduler": scheduler.render,
}


def render_sidebar() -> str:
    user = session.current_user()
    inst = session.current_instance()

    with st.sidebar:
        st.title("📊 Sonarr Analyzer")
        st.markdown(f"### v{__version__}")
        st.markdown("---")
        st.markdown(f"**User:** {user['username']}")
        if inst != "default":
            st.markdown(f"**Instance:** `{inst}`")
        st.markdown("---")

        page = st.radio("Navigation", options=list(PAGES), label_visibility="collapsed")
        st.markdown("---")

        if st.session_state.get("analysis_df") is not None:
            df = st.session_state["analysis_df"]
            st.markdown("### Last Analysis")
            st.metric("Series", len(df))
            st.metric("Storage", f"{df['total_size_gb'].sum():.2f} GB")

        render_history_summary(user["id"], inst)

        st.markdown("---")
        if st.button("🚪 Logout", type="secondary"):
            session.logout()
    return page


def render_history_summary(user_id: int, inst: str) -> None:
    db = get_history_db()
    dates = db.get_analysis_dates(user_id, inst)
    if not dates:
        return
    st.markdown("---")
    st.markdown("### Historical Data")
    st.metric("Analyses Saved", len(dates))
    st.caption(f"Latest: {dates[0][:10]}")

    if len(dates) < 2:
        return
    # Recompute when a newer analysis lands (e.g. from the background scheduler)
    delta = st.session_state.get("sidebar_delta")
    if delta is None or delta["latest"] != dates[0]:
        comparison = db.compare_dates(user_id, dates[1], dates[0], inst)
        if comparison is None:
            return
        delta = {
            "latest": dates[0],
            "new": int((comparison["status"] == "new").sum()),
            "removed": int((comparison["status"] == "removed").sum()),
            "storage_change": float(comparison["size_change_gb"].sum()),
            "date_from": dates[1][:10],
            "date_to": dates[0][:10],
        }
        st.session_state["sidebar_delta"] = delta

    st.markdown("**Since previous:**")
    st.caption(f"🆕 {delta['new']} new  ·  🗑️ {delta['removed']} removed")
    change = delta["storage_change"]
    icon = "🔴" if change > 0 else "🟢"
    st.caption(f"{icon} {change:+.1f} GB  ({delta['date_from']} → {delta['date_to']})")


def main() -> None:
    get_scheduler()

    if not get_user_manager().has_users():
        login.render_first_run()
        return

    if not session.is_logged_in() or not session.refresh_user():
        login.render_login()
        return

    page = render_sidebar()
    PAGES[page]()


if __name__ == "__main__":
    main()
