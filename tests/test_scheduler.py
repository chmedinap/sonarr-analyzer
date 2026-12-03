"""
Tests for schedule claiming and the background scheduler.
"""

import sqlite3
import threading
from datetime import datetime, timedelta

import pandas as pd
import pytest

from sonarr_analyzer import scheduler as scheduler_mod
from sonarr_analyzer.analysis import AnalysisResult
from sonarr_analyzer.scheduler import Scheduler
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.sonarr_client import SonarrError
from sonarr_analyzer.storage import DATE_FORMAT, HistoryDatabase


@pytest.fixture
def stores(tmp_path):
    history = HistoryDatabase(str(tmp_path / "history.db"))
    tokens = TokenManager(str(tmp_path / "tokens.db"), str(tmp_path / ".key"))
    return history, tokens


def _make_due(history, user_id, instance, hours_ago=1, mode="full"):
    history.save_schedule(user_id, instance, 24, mode=mode)
    past = (datetime.now() - timedelta(hours=hours_ago)).strftime(DATE_FORMAT)
    conn = sqlite3.connect(history.db_path)
    conn.execute(
        "UPDATE schedules SET next_run=? WHERE user_id=? AND instance_name=?",
        (past, user_id, instance),
    )
    conn.commit()
    conn.close()


def _fake_result():
    df = pd.DataFrame(
        {
            "series_id": [1],
            "title": ["A"],
            "year": ["2020"],
            "status": ["ended"],
            "episode_count": [2],
            "total_size_gb": [1.0],
            "avg_size_mb": [512.0],
            "z_score": [0.0],
            "is_outlier": [False],
            "primary_quality": ["HD"],
        }
    )
    stats = {"mean": 512.0, "std": 0.0, "outlier_count": 0, "outlier_percentage": 0.0}
    return AnalysisResult(df, pd.DataFrame(), stats, total_series=1)


def test_claim_moves_next_run_forward(stores):
    history, _ = stores
    _make_due(history, 1, "default")

    claimed = history.claim_due_schedules()
    assert [c["instance_name"] for c in claimed] == ["default"]
    assert history.claim_due_schedules() == []
    next_run = datetime.strptime(history.get_schedule(1, "default")["next_run"], DATE_FORMAT)
    assert next_run > datetime.now() + timedelta(hours=23)


def test_paused_schedules_are_not_claimed(stores):
    history, _ = stores
    _make_due(history, 1, "default")
    history.set_schedule_enabled(1, "default", False)
    assert history.claim_due_schedules() == []


def test_concurrent_claims_run_each_schedule_once(stores):
    history, _ = stores
    for i in range(5):
        _make_due(history, 1, f"inst{i}")

    results = []
    barrier = threading.Barrier(4)

    def claim():
        barrier.wait()
        results.extend(history.claim_due_schedules())

    threads = [threading.Thread(target=claim) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r["instance_name"] for r in results) == [f"inst{i}" for i in range(5)]


def test_missing_credentials_are_recorded_as_error(stores):
    history, tokens = stores
    _make_due(history, 1, "ghost")

    assert Scheduler(history, tokens).run_due() == 1
    sched = history.get_schedule(1, "ghost")
    assert sched["last_status"] == "error"
    assert "No token found" in sched["last_error"]
    # Not due again until the next period, so a failing instance doesn't retry every tick
    assert history.claim_due_schedules() == []


def test_sonarr_failure_is_recorded(stores, monkeypatch):
    history, tokens = stores
    tokens.save_token(1, "http://sonarr:8989", "k", "default")
    _make_due(history, 1, "default")

    def fail(client, **kw):
        raise SonarrError("Connection failed")

    monkeypatch.setattr(scheduler_mod, "run_analysis", fail)
    Scheduler(history, tokens).run_due()
    assert history.get_schedule(1, "default")["last_error"] == "Connection failed"


def test_successful_run_saves_history(stores, monkeypatch):
    history, tokens = stores
    tokens.save_token(1, "http://sonarr:8989", "k", "default")
    tokens.save_token(1, "http://sonarr4k:8989", "k", "4k")
    _make_due(history, 1, "default")
    _make_due(history, 1, "4k")

    monkeypatch.setattr(scheduler_mod, "run_analysis", lambda client, **kw: _fake_result())
    assert Scheduler(history, tokens).run_due() == 2

    for inst in ("default", "4k"):
        assert len(history.get_analysis_dates(1, inst)) == 1
        sched = history.get_schedule(1, inst)
        assert sched["last_status"] == "ok"
        assert sched["last_error"] is None


def test_only_due_schedules_run(stores, monkeypatch):
    history, tokens = stores
    tokens.save_token(1, "http://sonarr:8989", "k", "default")
    history.save_schedule(1, "default", 24)

    monkeypatch.setattr(scheduler_mod, "run_analysis", lambda client, **kw: _fake_result())
    assert Scheduler(history, tokens).run_due() == 0


def test_background_thread_runs_and_stops(stores, monkeypatch):
    history, tokens = stores
    tokens.save_token(1, "http://sonarr:8989", "k", "default")
    _make_due(history, 1, "default")
    ran = threading.Event()

    def fake(client, **kw):
        ran.set()
        return _fake_result()

    monkeypatch.setattr(scheduler_mod, "run_analysis", fake)
    sched = Scheduler(history, tokens, poll_seconds=1)
    sched.start()
    try:
        assert ran.wait(5)
    finally:
        sched.stop(timeout=5)
    assert not sched._thread.is_alive()


def test_schedule_mode_is_passed_to_the_analysis(stores, monkeypatch):
    history, tokens = stores
    tokens.save_token(1, "http://sonarr:8989", "k", "default")
    _make_due(history, 1, "default", mode="fast")
    modes = []

    def fake(client, **kw):
        modes.append(kw.get("mode"))
        return _fake_result()

    monkeypatch.setattr(scheduler_mod, "run_analysis", fake)
    Scheduler(history, tokens).run_due()
    Scheduler(history, tokens).run_one(1, "default")  # "Run Now" uses the schedule's mode too
    assert modes == ["fast", "fast"]


def test_partial_analysis_is_not_saved(stores, monkeypatch):
    """Series that failed to load would show up in history as a fake storage drop."""
    history, tokens = stores
    tokens.save_token(1, "http://sonarr:8989", "k", "default")
    _make_due(history, 1, "default")
    result = _fake_result()
    result.failed_series = ["B", "C"]

    monkeypatch.setattr(scheduler_mod, "run_analysis", lambda client, **kw: result)
    Scheduler(history, tokens).run_due()
    assert history.get_analysis_dates(1, "default") == []
    sched = history.get_schedule(1, "default")
    assert sched["last_status"] == "error"
    assert "Could not fetch 2 series" in sched["last_error"]


def test_inactive_users_are_skipped(stores, tmp_path, monkeypatch):
    from sonarr_analyzer.auth import UserManager

    history, tokens = stores
    users = UserManager(str(tmp_path / "users.db"))
    users.create_user("alice", "password123")
    users.create_user("bob", "password123")
    alice = users.get_user_by_username("alice")["id"]
    bob = users.get_user_by_username("bob")["id"]
    users.set_active(bob, False)
    for uid in (alice, bob, 999):  # 999: deleted user
        tokens.save_token(uid, "http://sonarr:8989", "k", "default")
        _make_due(history, uid, "default")

    monkeypatch.setattr(scheduler_mod, "run_analysis", lambda client, **kw: _fake_result())
    assert Scheduler(history, tokens, user_manager=users).run_due() == 1
    assert history.get_analysis_dates(alice, "default") != []
    assert history.get_analysis_dates(bob, "default") == []


def test_demo_mode_runs_no_scheduler(monkeypatch, tmp_path):
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    monkeypatch.setenv("SONARR_ANALYZER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(Scheduler, "run_forever", lambda self: pytest.fail("scheduler ran"))
    scheduler_mod.main()
