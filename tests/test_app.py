"""
UI tests with Streamlit's AppTest: first run, login, navigation, every page with and
without data, analyses against a mocked Sonarr, logout and session invalidation.

AppTest re-runs the whole script on a click inside an st.dialog (a browser re-runs only
the dialog), so dialogs are tested for opening; their actions are tested directly.
"""

import json
import re
import sqlite3
import tomllib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest
import responses
import streamlit as st
from streamlit.testing.v1 import AppTest
from streamlit.util import calc_hash

from sonarr_analyzer import tls
from sonarr_analyzer.ui import resources
from sonarr_analyzer.ui.pages import profile
from sonarr_analyzer.ui.pages.config import delete_instance
from sonarr_analyzer.ui.pages.users import delete_user_and_data

APP = str(Path(__file__).parent.parent / "app.py")
PAGES = ["dashboard", "analysis", "history", "scheduler", "instances", "users", "profile"]
TITLES = {
    "dashboard": "Dashboard",
    "analysis": "Analysis",
    "history": "History",
    "scheduler": "Scheduler",
    "instances": "Instances",
    "users": "Users",
    "profile": "My profile",
}
BASE = "http://sonarr:8989"


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SONARR_ANALYZER_SCHEDULER", "0")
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


def _go(at, page):
    """
    Open a page. The app switches page via st.switch_page, but AppTest keeps its own
    current page (a browser keeps it in the URL), so point AppTest at it as well.
    """
    at.session_state["nav_target"] = page
    at._page_hash = calc_hash(page)
    at.run()
    return at


def _assert_ok(at):
    assert not at.exception, [e.value for e in at.exception]


def _title(at):
    return at.title[0].value if len(at.title) else None


def _uid(at):
    return at.session_state.user["id"]


def _sample_df(**extra):
    df = pd.DataFrame(
        {
            "series_id": [1, 2, 3],
            "title": ["A", "B", "C"],
            "episode_count": [10, 5, 8],
            "total_size_gb": [50.0, 20.0, 30.0],
            "avg_size_mb": [5120.0, 4096.0, 3840.0],
            "z_score": [2.5, -0.5, -1.0],
            "is_outlier": [True, False, False],
            "primary_quality": ["Bluray-1080p", "WEBDL-1080p", "HDTV-720p"],
            "primary_codec": ["H.264", "HEVC", "H.264"],
            "mb_per_min": [80.0, 20.0, 15.0],
            "total_minutes": [600.0, 250.0, 400.0],
            "potential_savings_gb": [25.0, 0.0, 2.0],
            "target_mb_per_min": [40.0, None, 7.5],
        }
    )
    return df.assign(**extra)


STATS = {
    "metric": "mb_per_min",
    "mean": 38.0,
    "std": 30.0,
    "outlier_count": 1,
    "outlier_percentage": 33.3,
}


def _seed_history(user_id, instance="default"):
    """Three full analyses a fortnight apart, growing, with disk data."""
    db = resources.get_history_db()
    for i, day in enumerate(("2026-09-01", "2026-09-15", "2026-10-01")):
        df = _sample_df(total_size_gb=_sample_df()["total_size_gb"] + i * 10)
        db.save_analysis(
            user_id,
            df,
            STATS,
            f"{day} 03:00:00",
            instance_name=instance,
            disk_total_gb=13000,
            disk_free_gb=2100 - i * 30,
            recoverable_gb=27.0,
            candidate_count=2,
            source="scheduled" if i else "manual",
            triggered_by="alice",
        )
    return db


# ---------------------------------------------------------------------------
# Authentication and navigation
# ---------------------------------------------------------------------------


def test_first_run_creates_account_then_login():
    at = _app()
    _assert_ok(at)
    assert any("first account" in c.value for c in at.caption)

    at.text_input[0].input("alice")
    at.text_input[1].input("password123")
    at.text_input[2].input("password123")
    at.button[0].click().run()
    _assert_ok(at)
    assert resources.get_user_manager().get_user_by_username("alice") is not None

    at = _login(_app())
    _assert_ok(at)
    assert at.session_state.logged_in
    assert _title(at) == "Dashboard"


def test_wrong_password_shows_error():
    resources.get_user_manager().create_user("alice", "password123")
    at = _login(_app(), password="wrong-password")
    _assert_ok(at)
    assert any("Invalid username or password" in e.value for e in at.error)


@pytest.fixture
def logged_in():
    resources.get_user_manager().create_user("alice", "password123")
    at = _login(_app())
    _assert_ok(at)
    return at


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_empty(logged_in, page):
    _go(logged_in, page)
    _assert_ok(logged_in)
    assert _title(logged_in) == TITLES[page]


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_with_data(logged_in, page):
    user_id = _uid(logged_in)
    resources.get_token_manager().save_token(user_id, BASE, "abcd1234", "default")
    _seed_history(user_id)
    resources.get_history_db().save_schedule(user_id, "default", 24)
    logged_in.session_state["current_instance"] = "default"
    logged_in.session_state["current_sonarr_url"] = BASE
    logged_in.session_state["current_api_key"] = "abcd1234"
    _go(logged_in, page)
    _assert_ok(logged_in)
    assert _title(logged_in) == TITLES[page]


def test_dashboard_metrics_from_history(logged_in):
    _seed_history(_uid(logged_in))
    _go(logged_in, "dashboard")
    metrics = {m.label: m.value for m in logged_in.metric}
    assert list(metrics) == ["Runway", "Free disk", "Recoverable", "Storage", "Outliers"]
    assert metrics["Recoverable"] == "27 GB"
    assert metrics["Free disk"] == "1.99 TB"  # 2040 GB
    assert metrics["Runway"].startswith("~")
    # Counts moved to the header. Re-encoding 27 GB at +61 GB/mo buys under half a month,
    # so the forecast line leaves it out (test_library covers the line with a gain)
    assert any("3 series · 23 episodes" in c.value for c in logged_in.caption)
    assert any(m.value.startswith("Disk full ≈") for m in logged_in.markdown)
    # Seeded data is from 2026: older than a month with no schedule
    assert any("days old" in w.value for w in logged_in.warning)
    assert [b.label for b in logged_in.button if b.label == "New analysis"]


def test_links_switch_page_and_tab(logged_in):
    _seed_history(_uid(logged_in))
    _go(logged_in, "dashboard")
    logged_in.button(key="dash_cands").click().run()
    _assert_ok(logged_in)
    assert _title(logged_in) == "Analysis"
    assert logged_in.session_state["analysis_tab"] == "Savings & outliers"


def test_logout_clears_previous_users_results(logged_in):
    logged_in.session_state["analysis_result"] = object()
    logged_in.button(key="logout").click().run()
    _assert_ok(logged_in)
    assert "analysis_result" not in logged_in.session_state
    assert any("Sign in" in b.label for b in logged_in.button)


def test_deleted_user_session_is_invalidated(logged_in):
    um = resources.get_user_manager()
    um.create_user("bob", "password123")
    assert um.delete_user(um.get_user_by_username("alice")["id"])[0]

    logged_in.run()
    _assert_ok(logged_in)
    assert "logged_in" not in logged_in.session_state


def test_sidebar_instance_switch_clears_results(logged_in):
    user_id = _uid(logged_in)
    tm = resources.get_token_manager()
    tm.save_token(user_id, "http://a:8989", "k", "a")
    tm.save_token(user_id, "http://b:8989", "k", "b")
    logged_in.session_state["current_instance"] = "a"
    logged_in.session_state["current_sonarr_url"] = "http://a:8989"
    logged_in.run()
    logged_in.session_state["analysis_result"] = object()

    logged_in.selectbox(key="sidebar_instance").set_value("b").run()
    _assert_ok(logged_in)
    assert logged_in.session_state["current_instance"] == "b"
    assert "analysis_result" not in logged_in.session_state


# ---------------------------------------------------------------------------
# Analysis against a mocked Sonarr
# ---------------------------------------------------------------------------


def _mock_sonarr():
    series = [
        {
            "id": i,
            "title": f"Show {i}",
            "year": 2020,
            "status": "ended",
            "statistics": {"episodeFileCount": 4, "sizeOnDisk": i * 4 * 1024**3},
        }
        for i in (1, 2, 3)
    ]
    responses.get(f"{BASE}/api/v3/series", json=series)

    def episode_files(request):
        sid = int(parse_qs(urlparse(request.url).query)["seriesId"][0])
        size = (5000 if sid == 3 else 500) * 1024**2
        files = [
            {
                "id": sid * 10 + n,
                "seriesId": sid,
                "size": size,
                "relativePath": f"e{n}.mkv",
                "quality": {"quality": {"name": "WEBDL-1080p", "resolution": 1080}},
                "mediaInfo": {"videoCodec": "x264" if sid == 3 else "x265", "runTime": "22:00"},
            }
            for n in range(4)
        ]
        return 200, {}, json.dumps(files)

    responses.add_callback(
        responses.GET, re.compile(rf"{BASE}/api/v3/episodefile.*"), callback=episode_files
    )
    responses.get(
        f"{BASE}/api/v3/diskspace",
        json=[
            {"path": "/", "freeSpace": 1 * 1024**4, "totalSpace": 2 * 1024**4},
            {"path": "/tv", "freeSpace": 3 * 1024**4, "totalSpace": 8 * 1024**4},
        ],
    )
    responses.get(f"{BASE}/api/v3/rootfolder", json=[{"path": "/tv/Series"}])


def _activate(at):
    user_id = _uid(at)
    resources.get_token_manager().save_token(user_id, BASE, "key", "default")
    at.session_state["current_instance"] = "default"
    at.session_state["current_sonarr_url"] = BASE
    at.session_state["current_api_key"] = "key"
    return user_id


def _run_button(at):
    return [b for b in at.button if b.label == "Run analysis"][0]


@responses.activate
def test_full_analysis_from_ui(logged_in):
    _mock_sonarr()
    user_id = _activate(logged_in)
    _go(logged_in, "analysis")
    _run_button(logged_in).click().run()
    _assert_ok(logged_in)
    assert not logged_in.error, [e.value for e in logged_in.error]
    assert any(s.value.startswith("Complete · 3 series, 12 files") for s in logged_in.success)

    result = logged_in.session_state["analysis_result"]
    assert sorted(result.analysis_df["series_id"]) == [1, 2, 3]
    db = resources.get_history_db()
    date = db.get_analysis_dates(user_id, "default")[0]
    summary = db.get_summary(user_id, date, "default")
    # Only the disk holding the root folder counts, not "/"
    assert summary["disk_total_gb"] == 8 * 1024
    assert summary["source"] == "manual"
    assert summary["triggered_by"] == "alice"
    assert summary["duration_s"] is not None


@responses.activate
def test_fast_analysis_from_ui(logged_in):
    _mock_sonarr()
    user_id = _activate(logged_in)
    _go(logged_in, "analysis")
    logged_in.segmented_control(key="analysis_mode").set_value("Fast").run()
    _run_button(logged_in).click().run()
    _assert_ok(logged_in)
    assert any("fast mode" in s.value for s in logged_in.success)
    assert not any("episodefile" in c.request.url for c in responses.calls)
    db = resources.get_history_db()
    date = db.get_analysis_dates(user_id, "default")[0]
    assert db.get_summary(user_id, date, "default")["mode"] == "fast"


@responses.activate
def test_unreachable_sonarr_shows_error(logged_in):
    responses.get(f"{BASE}/api/v3/series", status=401)
    _activate(logged_in)
    _go(logged_in, "analysis")
    _run_button(logged_in).click().run()
    _assert_ok(logged_in)
    assert any("Authentication failed" in e.value for e in logged_in.error)


def test_analysis_page_shows_saved_analysis(logged_in):
    _seed_history(_uid(logged_in))
    _activate(logged_in)
    _go(logged_in, "analysis")
    _assert_ok(logged_in)
    assert any("saved analysis" in c.value for c in logged_in.caption)
    assert any("Recoverable by re-encoding" == m.label for m in logged_in.metric)


# ---------------------------------------------------------------------------
# History, scheduler, instances, users
# ---------------------------------------------------------------------------


def test_history_tabs_and_grouping(logged_in):
    _seed_history(_uid(logged_in))
    _go(logged_in, "history")
    _assert_ok(logged_in)
    metrics = {m.label: m.value for m in logged_in.metric}
    assert metrics["Disk full"].startswith("≈")
    logged_in.segmented_control(key="codec_group").set_value("Quality").run()
    _assert_ok(logged_in)
    logged_in.number_input(key="custom_capacity_tb").set_value(0.1).run()
    _assert_ok(logged_in)
    assert {m.label: m.value for m in logged_in.metric}["Disk full"] == "Now"


def test_series_trends_opens_on_the_series_that_grew_most(logged_in):
    db = resources.get_history_db()
    for day, sizes in (("2026-09-01", [50.0, 20.0, 30.0]), ("2026-10-01", [52.0, 20.0, 60.0])):
        db.save_analysis(_uid(logged_in), _sample_df(total_size_gb=sizes), STATS, f"{day} 03:00:00")
    # A series new in the latest analysis "grows" from nothing but has no trend to show
    new = _sample_df(series_id=[4, 2, 3], title=["D", "B", "C"], total_size_gb=[500.0, 20.0, 60.0])
    db.save_analysis(_uid(logged_in), new, STATS, "2026-10-15 03:00:00")
    logged_in.session_state["current_instance"] = "default"
    logged_in.session_state["history_tab"] = "Series trends"
    _go(logged_in, "history")
    _assert_ok(logged_in)
    assert logged_in.selectbox(key="trend_series").value == 3  # "C", last alphabetically


def test_scheduler_page_shows_errors_and_pauses(logged_in):
    user_id = _uid(logged_in)
    resources.get_token_manager().save_token(user_id, BASE, "k", "home")
    db = resources.get_history_db()
    db.save_schedule(user_id, "home", 24)
    db.record_schedule_result(user_id, "home", ok=False, error="Connection failed")

    _go(logged_in, "scheduler")
    _assert_ok(logged_in)
    assert any("Connection failed" in e.value for e in logged_in.error)

    logged_in.button(key="toggle_home").click().run()
    _assert_ok(logged_in)
    assert not db.get_schedule(user_id, "home")["enabled"]
    logged_in.button(key="toggle_home").click().run()
    assert db.get_schedule(user_id, "home")["enabled"]

    logged_in.segmented_control(key="freq_home").set_value(6).run()
    _assert_ok(logged_in)
    assert db.get_schedule(user_id, "home")["frequency_hours"] == 6


def test_create_schedule_from_ui(logged_in):
    user_id = _uid(logged_in)
    resources.get_token_manager().save_token(user_id, BASE, "k", "home")
    _go(logged_in, "scheduler")
    logged_in.segmented_control(key="new_sched_freq").set_value(1)
    logged_in.segmented_control(key="new_sched_mode").set_value("Fast")
    logged_in.button(key="save_schedule").click().run()
    _assert_ok(logged_in)
    schedule = resources.get_history_db().get_schedule(user_id, "home")
    assert (schedule["frequency_hours"], schedule["mode"]) == (1, "fast")


@responses.activate
def test_instance_test_records_status(logged_in):
    responses.get(f"{BASE}/api/v3/system/status", json={"appName": "Sonarr", "version": "4.0"})
    user_id = _uid(logged_in)
    resources.get_token_manager().save_token(user_id, BASE, "k", "home")
    _go(logged_in, "instances")
    logged_in.button(key="test_home").click().run()
    _assert_ok(logged_in)
    inst = resources.get_token_manager().list_instances(user_id)[0]
    assert inst["last_status"] == "connected"


def test_add_instance_from_form(logged_in):
    _go(logged_in, "instances")
    logged_in.text_input[0].input("anime")
    logged_in.text_input[1].input("sonarr-anime:8989")
    logged_in.text_input[2].input("secret")
    [b for b in logged_in.button if b.label == "Save instance"][0].click().run()
    _assert_ok(logged_in)
    instances = resources.get_token_manager().list_instances(_uid(logged_in))
    assert [(i["instance_name"], i["sonarr_url"]) for i in instances] == [
        ("anime", "http://sonarr-anime:8989")
    ]
    assert logged_in.session_state["current_instance"] == "anime"


def test_delete_instance_removes_its_schedule(logged_in):
    user_id = _uid(logged_in)
    resources.get_token_manager().save_token(user_id, BASE, "k", "home")
    db = _seed_history(user_id, "home")
    db.save_schedule(user_id, "home", 24)

    delete_instance(user_id, "home")
    assert resources.get_token_manager().list_instances(user_id) == []
    assert db.get_schedule(user_id, "home") is None
    assert db.get_analysis_dates(user_id, "home")  # history is kept


def test_user_dialogs_open(logged_in):
    um = resources.get_user_manager()
    um.create_user("bob", "password123")
    bob = um.get_user_by_username("bob")
    _go(logged_in, "users")
    logged_in.button(key=f"reset_user_{bob['id']}").click().run()
    _assert_ok(logged_in)
    assert any(b.label == "Reset password" for b in logged_in.button)
    logged_in.button(key=f"del_user_{bob['id']}").click().run()
    _assert_ok(logged_in)
    assert any(b.key == f"confirm_del_{bob['id']}" for b in logged_in.button)


def test_disable_user_from_ui(logged_in):
    um = resources.get_user_manager()
    um.create_user("bob", "password123")
    bob = um.get_user_by_username("bob")
    _go(logged_in, "users")
    logged_in.button(key=f"toggle_user_{bob['id']}").click().run()
    _assert_ok(logged_in)
    assert not um.get_user(bob["id"])["is_active"]


def test_delete_user_and_data_removes_their_data():
    um = resources.get_user_manager()
    um.create_user("alice", "password123")
    um.create_user("bob", "password123")
    bob = um.get_user_by_username("bob")
    resources.get_token_manager().save_token(bob["id"], "http://bob:8989", "k", "home")
    db = _seed_history(bob["id"], "home")
    db.save_schedule(bob["id"], "home", 24)

    ok, _ = delete_user_and_data(bob["id"], include_history=False)
    assert ok
    assert um.get_user(bob["id"]) is None
    assert resources.get_token_manager().list_instances(bob["id"]) == []
    assert db.list_schedules(bob["id"]) == []
    assert db.get_analysis_dates(bob["id"], "home")  # history kept on request


# ---------------------------------------------------------------------------
# My profile: mobile devices
# ---------------------------------------------------------------------------


def _texts(at):
    return " ".join(e.value for e in [*at.markdown, *at.caption])


def test_profile_without_devices_says_so(logged_in):
    _go(logged_in, "profile")
    _assert_ok(logged_in)
    assert "Mobile devices" in [h.value for h in logged_in.header]
    assert "No devices yet" in _texts(logged_in)


def test_profile_lists_and_revokes_own_devices(logged_in):
    um = resources.get_user_manager()
    token = um.create_api_token(_uid(logged_in), "Alice's iPhone")
    um.create_user("bob", "password123")
    um.create_api_token(um.get_user_by_username("bob")["id"], "Bob's Pixel")
    token_id = um.user_for_token(token)["token_id"]

    _go(logged_in, "profile")
    _assert_ok(logged_in)
    assert "Alice's iPhone" in _texts(logged_in)
    assert "Bob's Pixel" not in _texts(logged_in)

    logged_in.button(key=f"revoke_token_{token_id}").click().run()

    _assert_ok(logged_in)
    assert um.user_for_token(token) is None
    assert "Alice's iPhone" not in _texts(logged_in)
    assert [s.value for s in logged_in.success] == ["Alice's iPhone signed out"]


def test_device_names_are_shown_literally_not_as_markdown(logged_in):
    um = resources.get_user_manager()
    token = um.create_api_token(_uid(logged_in), "![x](http://tracker.example/p.png)")
    token_id = um.user_for_token(token)["token_id"]

    _go(logged_in, "profile")
    rendered = [m.value for m in logged_in.markdown if "tracker" in m.value]
    assert rendered and all("\\!\\[" in v for v in rendered)

    logged_in.button(key=f"revoke_token_{token_id}").click().run()
    assert "\\!\\[" in logged_in.success[0].value


# --- My profile: add a mobile device (QR) ------------------------------------------------


def test_pairing_uri_carries_url_code_and_fingerprint():
    uri = profile.pairing_uri("https://nas.local:8502/", "c0de", "ab" * 32)

    parsed = urlparse(uri)
    assert (parsed.scheme, parsed.netloc) == ("sonarranalyzer", "pair")
    assert parse_qs(parsed.query) == {
        "v": ["1"],
        "url": ["https://nas.local:8502"],
        "code": ["c0de"],
        "fp": ["ab" * 32],
    }


def test_pairing_uri_has_no_fingerprint_without_self_signed_tls():
    uri = profile.pairing_uri("https://sonarr.example.com", "c0de", None)
    assert "fp" not in parse_qs(urlparse(uri).query)


def test_default_server_address(monkeypatch):
    monkeypatch.delenv("SONARR_ANALYZER_PUBLIC_URL", raising=False)
    monkeypatch.delenv("SONARR_ANALYZER_TLS", raising=False)
    assert profile.default_server_address("nas.local:8501") == "http://nas.local:8502"
    assert profile.default_server_address(None) == "http://localhost:8502"
    monkeypatch.setenv("SONARR_ANALYZER_TLS", "self-signed")
    assert profile.default_server_address("192.168.1.10:8501") == "https://192.168.1.10:8502"
    monkeypatch.setenv("SONARR_ANALYZER_PUBLIC_URL", "https://sonarr.example.com/")
    assert profile.default_server_address("nas.local:8501") == "https://sonarr.example.com"


def _pairing_codes(tmp_path):
    conn = sqlite3.connect(tmp_path / "users.db")
    rows = conn.execute("SELECT user_id, used_at FROM pairing_codes").fetchall()
    conn.close()
    return rows


def test_add_device_dialog_creates_one_code(logged_in, tmp_path):
    _go(logged_in, "profile")
    logged_in.button(key="add_device").click().run()
    _assert_ok(logged_in)

    assert _pairing_codes(tmp_path) == [(_uid(logged_in), None)]
    assert any("Expires at" in c.value for c in logged_in.caption)
    logged_in.run()  # a rerun inside the open dialog must not mint another code
    assert len(_pairing_codes(tmp_path)) == 1


def test_profile_shows_the_certificate_fingerprint_with_self_signed_tls(
    logged_in, tmp_path, monkeypatch
):
    monkeypatch.setenv("SONARR_ANALYZER_TLS", "self-signed")
    cert, _ = tls.ensure_self_signed(tmp_path)

    _go(logged_in, "profile")

    assert tls.grouped(tls.fingerprint(cert)) in _texts(logged_in)


def test_device_table_headers_are_all_titled(logged_in):
    """An empty bold caption ("****") renders as a horizontal rule in the header row."""
    resources.get_user_manager().create_api_token(_uid(logged_in), "phone")
    _go(logged_in, "profile")
    captions = [c.value for c in logged_in.caption]
    assert "****" not in captions
    assert "**Actions**" in captions


def test_errors_never_show_tracebacks_in_the_browser():
    """Streamlit's default ("full") shows the traceback, file paths and code to anyone,
    including visitors who aren't signed in. The full traceback still goes to the logs."""
    config = tomllib.loads((Path(APP).parent / ".streamlit" / "config.toml").read_text())
    assert config["client"]["showErrorDetails"] == "none"


def test_existing_usernames_are_shown_literally(logged_in, tmp_path):
    """Accounts created before usernames were restricted must not render as Markdown."""
    um = resources.get_user_manager()
    um.create_user("placeholder", "password123")
    conn = sqlite3.connect(tmp_path / "users.db")
    conn.execute(
        "UPDATE users SET username = '![x](http://evil.example/p.png)' "
        "WHERE username = 'placeholder'"
    )
    conn.commit()
    conn.close()

    _go(logged_in, "users")

    rendered = [m.value for m in logged_in.markdown if "evil" in m.value]
    assert rendered and all("\\!\\[" in v for v in rendered)


def test_compose_file_bounds_the_logs():
    compose = (Path(APP).parent / "docker-compose.yml").read_text()
    bounded = r'logging:\s+driver: json-file\s+options:\s+max-size: "10m"\s+max-file: "3"'
    assert re.search(bounded, compose)


def test_the_project_logo_is_used_on_sign_in_and_in_the_app(monkeypatch):
    """One brand mark (the website's logo) instead of a Material icon in three sizes."""
    from sonarr_analyzer.ui.components import LOGO

    assert LOGO.is_file() and 'fill="#2b63c6"' in LOGO.read_text()
    calls = []
    monkeypatch.setattr(st, "logo", lambda image, **kw: calls.append((str(image), kw)))
    resources.get_user_manager().create_user("alice", "password123")
    at = _app()
    assert len(at.get("image")), "the sign-in page shows the logo"
    _login(at)
    _assert_ok(at)
    assert calls and calls[-1][0] == str(LOGO)
    assert not [m.value for m in at.markdown if m.value.startswith("####")]


# ---------------------------------------------------------------------------
# Demo mode (SONARR_ANALYZER_DEMO=1)
# ---------------------------------------------------------------------------

DEMO_PAGES = ["dashboard", "analysis", "history"]


def _seed_demo():
    """What sonarr_analyzer.demo.prepare leaves, minus the slow year of history."""
    um = resources.get_user_manager()
    um.create_user("demo", "unused-password")
    user_id = um.get_user_by_username("demo")["id"]
    for name in ("anime", "media-server"):
        resources.get_token_manager().save_token(user_id, "http://sonarr.invalid:8989", "k", name)
    _seed_history(user_id, "media-server")
    return user_id


@pytest.fixture
def demo_mode(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")


@pytest.fixture
def demo_app(demo_mode):
    _seed_demo()
    at = _app()
    _assert_ok(at)
    return at


def test_demo_enters_without_signing_in(demo_app):
    assert _title(demo_app) == "Dashboard"
    assert demo_app.session_state.user["username"] == "demo"
    assert not [b for b in demo_app.button if b.label == "Sign in"]


def test_demo_opens_on_media_server(demo_app):
    selector = demo_app.selectbox(key="sidebar_instance")
    assert selector.options == ["anime", "media-server"]
    assert selector.value == "media-server"
    assert demo_app.session_state["current_instance"] == "media-server"


def test_demo_has_no_sign_out(demo_app):
    assert not [b for b in demo_app.button if b.key == "logout"]


@pytest.mark.parametrize("page", DEMO_PAGES)
def test_demo_read_only_pages_render(demo_app, page):
    _go(demo_app, page)
    _assert_ok(demo_app)
    assert _title(demo_app) == TITLES[page]


@pytest.mark.parametrize("page", sorted(set(PAGES) - set(DEMO_PAGES)))
def test_demo_hides_every_other_page(demo_app, page):
    _go(demo_app, page)
    _assert_ok(demo_app)
    assert _title(demo_app) == "Dashboard"
    links = [link.proto.page for link in demo_app.get("page_link")]
    assert links and not [p for p in links if p.endswith(page)]


def test_demo_session_survives_the_daily_reset(demo_app):
    um = resources.get_user_manager()
    um.create_user("placeholder", "password123")  # the last user can't be deleted
    assert um.delete_user(um.get_user_by_username("demo")["id"])[0]
    um.create_user("demo", "another-password")

    demo_app.run()
    _assert_ok(demo_app)
    assert demo_app.session_state.user["id"] == um.get_user_by_username("demo")["id"]
    assert _title(demo_app) == "Dashboard"


def test_demo_without_its_data_says_so(demo_mode):
    at = _app()
    _assert_ok(at)
    assert any("demo data" in e.value for e in at.error)
    assert not at.text_input  # neither the first-run form nor sign-in


def _labels(at):
    return [b.label for b in at.button]


@pytest.mark.parametrize("page", DEMO_PAGES)
def test_demo_banner_on_every_page(demo_app, page):
    _go(demo_app, page)
    banner = [i.value for i in demo_app.info if "Demo with example data" in i.value]
    assert banner and "https://sonarr-analyzer.dev/docs/quick-start/" in banner[0]


def test_no_demo_banner_outside_demo_mode(logged_in):
    assert not [i for i in logged_in.info if "Demo with example data" in i.value]


def test_demo_dashboard_has_no_actions_that_write(demo_app):
    _go(demo_app, "dashboard")
    assert "New analysis" not in _labels(demo_app)
    assert not [b for b in demo_app.button if b.key == "dash_sched"]
    assert "History" in _labels(demo_app)


def test_demo_analysis_shows_the_saved_analysis_only(demo_app):
    _go(demo_app, "analysis")
    _assert_ok(demo_app)
    assert "Run analysis" not in _labels(demo_app)
    assert not [c for c in demo_app.caption if "sonarr.invalid" in c.value or "API key" in c.value]
    assert not demo_app.warning
    assert any("saved analysis" in c.value for c in demo_app.caption)


def test_demo_history_cannot_be_managed(demo_app):
    _go(demo_app, "history")
    _assert_ok(demo_app)
    assert not [e for e in demo_app.expander if "Manage history" in e.label]
    assert not {"Delete analysis", "Clean up older analyses"} & set(_labels(demo_app))
