"""
Tests for the history-based library overview (dashboard, sidebar, forecast).
"""

import pandas as pd
import pytest

from sonarr_analyzer.overview import change_status, load_overview
from sonarr_analyzer.storage import HistoryDatabase

STATS = {
    "metric": "avg_size_mb",
    "mean": 500.0,
    "std": 0.0,
    "outlier_count": 0,
    "outlier_percentage": 0.0,
}


def _df(size):
    return pd.DataFrame(
        {
            "series_id": [1],
            "title": ["A"],
            "episode_count": [10],
            "total_size_gb": [size],
            "avg_size_mb": [500.0],
            "z_score": [0.0],
            "is_outlier": [False],
        }
    )


@pytest.fixture
def db(tmp_path):
    return HistoryDatabase(str(tmp_path / "history.db"))


def test_empty_instance(db):
    ov = load_overview(db, 1, "default")
    assert not ov.has_data
    assert ov.runway is None and ov.recoverable_gb is None


def test_runway_and_reencode_gain(db):
    # +10 GB/day, 100 GB free at the last analysis -> ~10 days of runway
    for day, size in (("01", 100.0), ("02", 110.0), ("03", 120.0)):
        db.save_analysis(
            1,
            _df(size),
            STATS,
            f"2026-01-{day} 00:00:00",
            disk_total_gb=1000,
            disk_free_gb=100,
            recoverable_gb=50,
            candidate_count=4,
        )
    ov = load_overview(db, 1, "default")
    assert ov.runway.days == pytest.approx(10)
    assert ov.runway_with_reencode.days == pytest.approx(15)
    assert ov.runway_gain_days == pytest.approx(5)
    assert ov.candidate_count == 4
    assert ov.delta("total_storage_gb") == pytest.approx(10)


def test_fast_analyses_do_not_hide_savings(db):
    db.save_analysis(
        1, _df(100.0), STATS, "2026-01-01 00:00:00", recoverable_gb=50, candidate_count=4
    )
    db.save_analysis(1, _df(101.0), STATS, "2026-01-02 00:00:00", mode="fast")
    ov = load_overview(db, 1, "default")
    assert ov.latest["mode"] == "fast"
    assert ov.recoverable_gb == 50


def test_no_disk_data_means_no_runway(db):
    for day, size in (("01", 100.0), ("02", 110.0), ("03", 120.0)):
        db.save_analysis(1, _df(size), STATS, f"2026-01-{day} 00:00:00")
    ov = load_overview(db, 1, "default")
    assert ov.trend is not None and ov.runway is None


@pytest.mark.parametrize(
    "status, change, expected",
    [
        ("new", 5, "New"),
        ("removed", -5, "Removed"),
        ("existing", 2, "Grown"),
        ("existing", -2, "Shrunk"),
        ("existing", 0, "Unchanged"),
    ],
)
def test_change_status(status, change, expected):
    assert change_status(pd.Series({"status": status, "size_change_gb": change})) == expected
