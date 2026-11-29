"""
Tests for the Dashboard's decision figures: the metric strip, the forecast line with the
runway re-encoding buys, disk space that isn't the library, and the stale-data warning.
"""

from datetime import datetime

import pandas as pd
import pytest

from sonarr_analyzer.overview import load_overview
from sonarr_analyzer.storage import HistoryDatabase
from sonarr_analyzer.ui.components import fmt_every, signed_int, themed
from sonarr_analyzer.ui.library import (
    forecast_line,
    library_counts,
    library_metrics,
    staleness_warning,
)

STATS = {
    "metric": "mb_per_min",
    "mean": 30.0,
    "std": 5.0,
    "outlier_count": 0,
    "outlier_percentage": 0.0,
}


def _df(size_gb, episodes=10):
    return pd.DataFrame(
        {
            "series_id": [1, 2],
            "title": ["A", "B"],
            "episode_count": [episodes, 5],
            "total_size_gb": [size_gb, 100.0],
            "avg_size_mb": [500.0, 400.0],
            "z_score": [0.0, 0.0],
            "is_outlier": [False, False],
        }
    )


@pytest.fixture
def db(tmp_path):
    return HistoryDatabase(str(tmp_path / "history.db"))


def _seed(db, free=(2000, 1970, 1940), total=12000, recoverable=1000.0, episodes=(10, 10, 12)):
    """Library (2 series) grows 30 GB a fortnight (~65 GB/mo) to 1060 GB; disks hold `total` GB."""
    for i, day in enumerate(("2026-09-01", "2026-09-15", "2026-09-29")):
        db.save_analysis(
            1,
            _df(900.0 + 30 * i, episodes[i]),
            STATS,
            f"{day} 03:00:00",
            instance_name="home",
            disk_total_gb=total,
            disk_free_gb=free[i],
            recoverable_gb=recoverable,
            candidate_count=17,
        )
    return load_overview(db, 1, "home")


def test_strip_leads_with_the_decision_metrics(db):
    labels = [m["label"] for m in library_metrics(_seed(db))]
    assert labels == ["Runway", "Free disk", "Recoverable", "Storage", "Outliers"]


def test_recoverable_says_how_much_runway_re_encoding_buys(db):
    ov = _seed(db)
    rec = {m["label"]: m for m in library_metrics(ov)}["Recoverable"]
    gained = (ov.runway_with_reencode.days - ov.runway.days) / (365.25 / 12)
    assert rec["delta"] == f"17 series · +{gained:.0f} mo runway"


def test_free_disk_mentions_other_data_on_the_disks(db):
    ov = _seed(db)  # 12000 total - 1940 free - 1060 library = 9000 GB of other data
    assert ov.other_gb == pytest.approx(9000)
    free = {m["label"]: m for m in library_metrics(ov)}["Free disk"]
    assert (free["delta"], free["description"]) == ("of 11.72 TB", "8.79 TB other data")


def test_no_other_data_note_when_the_disks_hold_only_the_library(db):
    ov = _seed(db, free=(11000, 10970, 10935), total=12000)  # 12000 - 10935 - 1060 = 5 GB
    assert ov.other_gb is None
    free = {m["label"]: m for m in library_metrics(ov)}["Free disk"]
    assert (free["delta"], free["description"]) == ("of 11.72 TB", None)


def test_forecast_line_joins_disk_full_and_the_re_encoding_date(db):
    ov = _seed(db)
    line = forecast_line(ov)
    assert line.startswith(f"Disk full ≈ **{ov.runway.date:%b %Y}** · re-encoding → ")
    assert f"**{ov.runway_with_reencode.date:%b %Y}**" in line
    assert line.endswith("· +65 GB/mo")


def test_forecast_line_without_savings_shows_only_the_disk_date(db):
    ov = _seed(db, recoverable=0.0)
    assert forecast_line(ov) == f"Disk full ≈ **{ov.runway.date:%b %Y}** · +65 GB/mo"


def test_header_counts_show_only_nonzero_changes(db):
    assert library_counts(_seed(db)) == "2 series · 17 episodes (+2)"


def test_zero_change_has_no_delta_pill():
    assert signed_int(0) is None
    assert signed_int(3) == "+3"


def test_failed_schedule_is_reported_with_its_reason(db):
    ov = _seed(db)
    ov.schedule = {
        "enabled": 1,
        "frequency_hours": 24,
        "last_status": "error",
        "last_error": "Sonarr unreachable",
    }
    assert staleness_warning(ov, datetime(2026, 9, 29, 12)) == (
        "The last scheduled analysis failed: Sonarr unreachable"
    )


def test_old_data_is_flagged_after_two_missed_runs(db):
    ov = _seed(db)
    ov.schedule = {"enabled": 1, "frequency_hours": 24, "last_status": "ok"}
    assert staleness_warning(ov, datetime(2026, 9, 30, 12)) is None  # 33 h after
    assert staleness_warning(ov, datetime(2026, 10, 2, 12)) == (
        "The latest analysis is 3 days old, but the schedule runs daily."
    )


def test_unscheduled_data_is_flagged_after_a_month(db):
    ov = _seed(db)
    ov.schedule = None
    assert staleness_warning(ov, datetime(2026, 10, 20)) is None
    assert staleness_warning(ov, datetime(2026, 11, 5)) == "The latest analysis is 36 days old."


def test_fmt_every_reads_like_a_person():
    assert fmt_every(24) == "daily"
    assert fmt_every(168) == "weekly"
    assert fmt_every(6) == "every 6 h"
    assert fmt_every(48) == "every 2 d"


def test_themed_swaps_light_tokens_for_dark_ones():
    assert themed("#12784a", dark=True) == "#58c792"
    assert themed("#12784a", dark=False) == "#12784a"
    assert themed("#123456", dark=True) == "#123456"  # not a token
