"""
Sonarr Analyzer
Storage analysis for Sonarr libraries: outliers, re-encode savings, disk runway,
history and scheduled analyses. This module is only the shell: navigation, sidebar
and authentication gating; pages live in sonarr_analyzer/ui/pages.
"""

import logging
import os
from typing import Callable, Dict, List, Tuple

import streamlit as st

from sonarr_analyzer import __version__, demo
from sonarr_analyzer.config import demo_enabled
from sonarr_analyzer.overview import load_overview
from sonarr_analyzer.ui import session
from sonarr_analyzer.ui.components import (
    LOGO,
    fmt_datetime,
    fmt_relative,
    fmt_size,
    is_dark,
    literal,
)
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
from sonarr_analyzer.ui.resources import (
    get_history_db,
    get_scheduler,
    get_token_manager,
    get_user_manager,
)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

st.set_page_config(
    page_title="Sonarr Analyzer",
    page_icon=str(LOGO),
    layout="wide",
    # "auto": open on desktop, closed on phones (where an open sidebar covers the page)
    initial_sidebar_state="auto",
)

# The design's tighter page padding; the only CSS the app needs
LAYOUT_CSS = """
<style>
[data-testid="stMainBlockContainer"] { padding-top: 3rem; padding-left: 1.75rem;
                                       padding-right: 1.75rem; }
[data-testid="stSidebarUserContent"] { padding-top: 0.5rem; }
</style>
"""


def caption_css() -> str:
    """Captions in the theme's muted text colour at full opacity: Streamlit fades them with
    opacity 0.6, which gives 4.1-4.2:1 on the light backgrounds, under the 4.5:1 that small
    text needs."""
    color = "#9ba2ac" if is_dark() else "#5f6772"
    return f'<style>[data-testid="stCaptionContainer"] {{ color: {color}; opacity: 1; }}</style>'


PageSpec = Tuple[str, str, str, Callable[[], None]]  # key, title, icon, render
SECTIONS: List[Tuple[str, List[PageSpec]]] = [
    (
        "Library",
        [
            ("dashboard", "Dashboard", ":material/space_dashboard:", dashboard.render),
            ("analysis", "Analysis", ":material/query_stats:", analysis.render),
            ("history", "History & forecast", ":material/timeline:", history.render),
        ],
    ),
    ("Automation", [("scheduler", "Scheduler", ":material/schedule:", scheduler.render)]),
    (
        "Settings",
        [
            ("instances", "Instances", ":material/dns:", config.render),
            ("users", "Users", ":material/group:", users.render),
            ("profile", "My profile", ":material/person:", profile.render),
        ],
    ),
]


# The public demo is read-only: pages that change settings or data are never registered,
# so their URLs and actions don't exist there
DEMO_PAGES = ("dashboard", "analysis", "history")


def build_pages() -> Dict[str, "st.Page"]:
    demo_mode = demo_enabled()
    return {
        key: st.Page(render, title=title, icon=icon, url_path=key, default=key == "dashboard")
        for _, specs in SECTIONS
        for key, title, icon, render in specs
        if not demo_mode or key in DEMO_PAGES
    }


def render_instance_selector() -> None:
    user_id = session.current_user()["id"]
    names = [i["instance_name"] for i in get_token_manager().list_instances(user_id)]
    current = session.current_instance()
    if current not in names and st.session_state.get("current_sonarr_url"):
        names.append(current)  # used without saving
    if not names:
        st.caption("No Sonarr instance yet")
        if "instances" in PAGES:
            st.page_link(PAGES["instances"], label="Add an instance", icon=":material/add:")
        return

    def switch() -> None:
        session.activate_instance(st.session_state["sidebar_instance"])

    st.selectbox(
        "Instance",
        names,
        index=names.index(current) if current in names else 0,
        key="sidebar_instance",
        on_change=switch,
    )


def render_last_analysis() -> None:
    ov = load_overview(get_history_db(), session.current_user()["id"], session.current_instance())
    if not ov.has_data:
        return
    st.divider()
    change = ov.delta("total_storage_gb")
    rows = [
        ("Date", fmt_datetime(ov.latest["analysis_date"], with_year=False)),
        ("Storage", fmt_size(ov.latest["total_storage_gb"])),
    ]
    if change is not None:
        color = "red" if change > 0 else "green"
        rows.append(("Since previous", f":{color}[{fmt_size(change, signed=True)}]"))
    if ov.schedule and ov.schedule.get("enabled"):
        rows.append(("Next run", fmt_relative(ov.schedule.get("next_run"))))

    st.caption("**Last analysis**")
    for label, value in rows:
        left, right = st.columns([1, 1.3])
        left.caption(label)
        right.markdown(value)


def render_sidebar() -> None:
    user = session.current_user()
    # Top left of the sidebar, and of the page when the sidebar is closed (phones)
    st.logo(str(LOGO), size="large")
    with st.sidebar:
        st.markdown("**Sonarr Analyzer**")
        st.caption(f"`v{__version__}`")
        render_instance_selector()
        for section, specs in SECTIONS:
            keys = [key for key, *_ in specs if key in PAGES]
            if keys:
                st.caption(f"**{section.upper()}**")
            for key in keys:
                st.page_link(PAGES[key])
        render_last_analysis()
        st.divider()
        left, right = st.columns([3, 1], vertical_alignment="center")
        left.markdown(f":material/account_circle: {literal(user['username'])}")
        if not demo_enabled() and right.button(
            "", icon=":material/logout:", type="tertiary", help="Sign out", key="logout"
        ):
            session.logout()


PAGES: Dict[str, "st.Page"] = {}


# The banner is the page's first element: start below Streamlit's fixed header (3.75rem)
DEMO_CSS = '<style>[data-testid="stMainBlockContainer"] { padding-top: 4.5rem; }</style>'
DEMO_BANNER = (
    "**Demo with example data:** a made-up library, read-only. "
    "[Install your own →](https://sonarr-analyzer.dev/docs/quick-start/)"
)


def enter_demo() -> bool:
    """Sign this session in as the demo user, on the demo's main instance."""
    user = get_user_manager().get_user_by_username(demo.DEMO_USER)
    if user is None:
        return False
    session.login({"id": user["id"], "username": user["username"]})
    session.activate_instance(demo.PROFILES[0].name)
    return True


def main() -> None:
    get_scheduler()
    st.html(caption_css())  # also on the sign-in and first-run pages

    if demo_enabled():
        # No sign-in: every visitor is the demo user. After the daily reset recreates
        # that user, an open session simply enters again.
        if not (session.is_logged_in() and session.refresh_user()) and not enter_demo():
            st.error("The demo data is missing. It is created when the container starts.")
            return
    elif not get_user_manager().has_users():
        setup = st.Page(login.render_first_run, title="Create account", url_path="setup")
        st.navigation([setup], position="hidden").run()
        return
    elif not session.is_logged_in() or not session.refresh_user():
        sign_in = st.Page(login.render_login, title="Sign in", url_path="login")
        st.navigation([sign_in], position="hidden").run()
        return

    st.html(LAYOUT_CSS)
    PAGES.clear()
    PAGES.update(build_pages())
    current = st.navigation(list(PAGES.values()), position="hidden")

    target = st.session_state.pop("nav_target", None)
    if target in PAGES and PAGES[target].url_path != current.url_path:
        st.switch_page(PAGES[target])

    render_sidebar()
    if demo_enabled():
        st.html(DEMO_CSS)
        st.info(DEMO_BANNER, icon=":material/info:")
    current.run()


if __name__ == "__main__":
    main()
