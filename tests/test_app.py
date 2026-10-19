"""
UI smoke tests with Streamlit's AppTest: first run, login, every page, logout and
session invalidation.
"""

import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest
import responses
import streamlit as st
from streamlit.testing.v1 import AppTest

from sonarr_analyzer.ui import resources

APP = str(Path(__file__).parent.parent / "app.py")
PAGES = [
    "🏠 Dashboard",
    "🔍 Analysis",
    "📈 Historical Data",
    "🔑 Configuration",
    "👤 My Profile",
    "👥 User Management",
    "⏰ Scheduler",
]


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SONARR_ANALYZER_SCHEDULER", "0")
    monkeypatch.setattr("time.sleep", lambda s: None)
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def _app():
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    return at


def _login(at, username="alice", password="password123"):
    at.text_input[0].input(username)
    at.text_input[1].input(password)
    at.button[0].click().run()
    return at


def _assert_ok(at):
    assert not at.exception, [e.value for e in at.exception]


def test_first_run_creates_account_then_login():
    at = _app()
    _assert_ok(at)
    assert "Welcome" in at.title[0].value

    at.text_input[0].input("alice")
    at.text_input[1].input("password123")
    at.text_input[2].input("password123")
    at.button[0].click().run()
    _assert_ok(at)
    assert "Login" in at.title[0].value

    # AppTest (1.29) loses widget state after st.rerun(); log in from a fresh session
    at = _login(_app())
    _assert_ok(at)
    assert at.session_state.logged_in
    assert at.title[0].value == "🏠 Dashboard"


@pytest.fixture
def logged_in():
    resources.get_user_manager().create_user("alice", "password123")
    at = _login(_app())
    _assert_ok(at)
    return at


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders(logged_in, page):
    logged_in.sidebar.radio[0].set_value(page).run()
    _assert_ok(logged_in)


def test_history_pages_render_with_data(logged_in):
    user_id = logged_in.session_state.user["id"]
    df = pd.DataFrame(
        {
            "series_id": [1, 2],
            "title": ["A", "B"],
            "episode_count": [10, 5],
            "total_size_gb": [5.0, 2.0],
            "avg_size_mb": [512.0, 400.0],
            "z_score": [0.7, -0.7],
            "is_outlier": [False, False],
            "primary_quality": ["HD", "SD"],
        }
    )
    stats = {"mean": 456.0, "std": 79.0, "outlier_count": 0, "outlier_percentage": 0.0}
    db = resources.get_history_db()
    for day in ("01", "02", "03"):
        db.save_analysis(user_id, df, stats, f"2024-01-{day} 10:00:00")

    for page in ("🏠 Dashboard", "📈 Historical Data"):
        logged_in.sidebar.radio[0].set_value(page).run()
        _assert_ok(logged_in)


def test_logout_clears_previous_users_results(logged_in):
    logged_in.session_state["analysis_df"] = pd.DataFrame({"total_size_gb": [1.0]})
    logged_in.sidebar.button[0].click().run()
    _assert_ok(logged_in)
    assert "analysis_df" not in logged_in.session_state
    assert "Login" in logged_in.title[0].value


def test_deleted_user_session_is_invalidated(logged_in):
    um = resources.get_user_manager()
    um.create_user("bob", "password123")
    alice = um.get_user_by_username("alice")
    assert um.delete_user(alice["id"])[0]

    logged_in.run()
    _assert_ok(logged_in)
    assert "Login" in logged_in.title[0].value
    assert "logged_in" not in logged_in.session_state


@responses.activate
def test_run_analysis_from_ui(logged_in):
    base = "http://sonarr:8989"
    series = [{"id": i, "title": f"Show {i}", "year": 2020, "status": "ended"} for i in (1, 2, 3)]
    responses.get(f"{base}/api/v3/series", json=series)

    def episode_files(request):
        sid = int(parse_qs(urlparse(request.url).query)["seriesId"][0])
        size = (5000 if sid == 3 else 500) * 1024**2
        files = [
            {"id": sid * 10 + n, "seriesId": sid, "size": size, "relativePath": f"e{n}.mkv"}
            for n in range(4)
        ]
        return 200, {}, json.dumps(files)

    responses.add_callback(
        responses.GET, re.compile(rf"{base}/api/v3/episodefile.*"), callback=episode_files
    )

    responses.get(
        f"{base}/api/v3/diskspace",
        json=[
            {"path": "/", "freeSpace": 1 * 1024**4, "totalSpace": 2 * 1024**4},
            {"path": "/tv", "freeSpace": 3 * 1024**4, "totalSpace": 8 * 1024**4},
        ],
    )
    responses.get(f"{base}/api/v3/rootfolder", json=[{"path": "/tv/Series"}])

    user_id = logged_in.session_state.user["id"]
    resources.get_token_manager().save_token(user_id, base, "key", "default")
    logged_in.session_state["current_instance"] = "default"
    logged_in.session_state["current_sonarr_url"] = base
    logged_in.session_state["current_api_key"] = "key"
    logged_in.sidebar.radio[0].set_value("🔍 Analysis").run()

    run = [b for b in logged_in.button if b.label == "🚀 Run Analysis"][0]
    run.click().run()
    _assert_ok(logged_in)
    assert not logged_in.error, [e.value for e in logged_in.error]

    df = logged_in.session_state["analysis_df"]
    assert sorted(df["series_id"]) == [1, 2, 3]
    db = resources.get_history_db()
    dates = db.get_analysis_dates(user_id, "default")
    assert len(dates) == 1
    # Only the disk holding the root folder counts, not "/"
    summary = db.get_summary(user_id, dates[0], "default")
    assert summary["disk_total_gb"] == 8 * 1024
    assert summary["disk_free_gb"] == 3 * 1024

    logged_in.sidebar.radio[0].set_value("🏠 Dashboard").run()
    _assert_ok(logged_in)
    assert any("TB free" in m.value for m in logged_in.markdown)


def test_switching_instance_clears_results(logged_in):
    user_id = logged_in.session_state.user["id"]
    tm = resources.get_token_manager()
    tm.save_token(user_id, "http://a:8989", "k", "a")
    tm.save_token(user_id, "http://b:8989", "k", "b")

    logged_in.sidebar.radio[0].set_value("🔑 Configuration").run()
    logged_in.session_state["analysis_df"] = pd.DataFrame({"total_size_gb": [1.0]})
    logged_in.session_state["current_instance"] = "a"
    logged_in.session_state["current_sonarr_url"] = "http://a:8989"
    logged_in.run()

    activate = [b for b in logged_in.button if b.label == "🔓 Activate"]
    assert len(activate) == 1
    activate[0].click().run()
    _assert_ok(logged_in)
    assert logged_in.session_state["current_instance"] == "b"
    assert "analysis_df" not in logged_in.session_state


def test_delete_user_from_ui_removes_their_data(logged_in):
    um = resources.get_user_manager()
    um.create_user("bob", "password123")
    bob = um.get_user_by_username("bob")
    resources.get_token_manager().save_token(bob["id"], "http://bob:8989", "k", "home")
    resources.get_history_db().save_schedule(bob["id"], "home", 24)

    logged_in.sidebar.radio[0].set_value("👥 User Management").run()
    logged_in.button(key=f"del_user_{bob['id']}").click().run()
    _assert_ok(logged_in)
    assert um.get_user(bob["id"]) is not None  # first click only asks for confirmation

    logged_in.button(key=f"del_user_{bob['id']}").click().run()
    _assert_ok(logged_in)
    assert um.get_user(bob["id"]) is None
    assert resources.get_token_manager().list_instances(bob["id"]) == []
    assert resources.get_history_db().list_schedules(bob["id"]) == []


def test_reset_password_from_ui(logged_in):
    um = resources.get_user_manager()
    um.create_user("bob", "password123")
    bob = um.get_user_by_username("bob")

    logged_in.sidebar.radio[0].set_value("👥 User Management").run()
    logged_in.text_input(key=f"reset_pw_{bob['id']}").input("brandnew123")
    logged_in.button(key=f"reset_user_{bob['id']}").click().run()
    _assert_ok(logged_in)
    assert um.authenticate("bob", "brandnew123")[0]


def test_scheduler_page_shows_errors_and_pauses(logged_in):
    user_id = logged_in.session_state.user["id"]
    resources.get_token_manager().save_token(user_id, "http://sonarr:8989", "k", "home")
    db = resources.get_history_db()
    db.save_schedule(user_id, "home", 24)
    db.record_schedule_result(user_id, "home", ok=False, error="🔌 Connection failed")

    logged_in.sidebar.radio[0].set_value("⏰ Scheduler").run()
    _assert_ok(logged_in)
    assert any("Connection failed" in e.value for e in logged_in.error)

    logged_in.button(key="toggle_sched_home").click().run()
    _assert_ok(logged_in)
    assert not db.get_schedule(user_id, "home")["enabled"]

    logged_in.button(key="toggle_sched_home").click().run()
    _assert_ok(logged_in)
    assert db.get_schedule(user_id, "home")["enabled"]


def test_create_schedule_from_ui(logged_in):
    user_id = logged_in.session_state.user["id"]
    resources.get_token_manager().save_token(user_id, "http://sonarr:8989", "k", "home")

    logged_in.sidebar.radio[0].set_value("⏰ Scheduler").run()
    logged_in.selectbox(key="sched_freq").set_value(1)
    logged_in.button(key="save_schedule").click().run()
    _assert_ok(logged_in)
    assert resources.get_history_db().get_schedule(user_id, "home")["frequency_hours"] == 1


@responses.activate
def test_fast_analysis_from_ui(logged_in):
    base = "http://sonarr:8989"
    series = [
        {
            "id": i,
            "title": f"Show {i}",
            "statistics": {"episodeFileCount": 3, "sizeOnDisk": i * 1024**3},
        }
        for i in (1, 2, 3)
    ]
    responses.get(f"{base}/api/v3/series", json=series)
    responses.get(f"{base}/api/v3/diskspace", json=[])
    responses.get(f"{base}/api/v3/rootfolder", json=[])
    logged_in.session_state["current_instance"] = "default"
    logged_in.session_state["current_sonarr_url"] = base
    logged_in.session_state["current_api_key"] = "key"
    logged_in.sidebar.radio[0].set_value("🔍 Analysis").run()

    logged_in.radio(key="analysis_mode").set_value("fast").run()
    [b for b in logged_in.button if b.label == "🚀 Run Analysis"][0].click().run()
    _assert_ok(logged_in)
    assert any("fast mode" in m.value for m in logged_in.success)
    # Only the series list was requested (plus the optional disk endpoints)
    assert not any("episodefile" in c.request.url for c in responses.calls)
    user_id = logged_in.session_state.user["id"]
    db = resources.get_history_db()
    date = db.get_analysis_dates(user_id, "default")[0]
    assert db.get_summary(user_id, date, "default")["mode"] == "fast"


def test_codec_tab_groups_by_quality_or_codec(logged_in):
    user_id = logged_in.session_state.user["id"]
    df = pd.DataFrame(
        {
            "series_id": [1, 2],
            "title": ["A", "B"],
            "episode_count": [10, 5],
            "total_size_gb": [5.0, 2.0],
            "avg_size_mb": [512.0, 400.0],
            "z_score": [0.7, -0.7],
            "is_outlier": [False, False],
            "primary_quality": ["HDTV-1080p", "WEBDL-1080p"],
            "primary_codec": ["HEVC", "H.264"],
        }
    )
    stats = {"mean": 456.0, "std": 79.0, "outlier_count": 0, "outlier_percentage": 0.0}
    resources.get_history_db().save_analysis(user_id, df, stats, "2024-01-01 10:00:00")

    logged_in.sidebar.radio[0].set_value("📈 Historical Data").run()
    _assert_ok(logged_in)
    logged_in.radio(key="codec_group").set_value("quality").run()
    _assert_ok(logged_in)
