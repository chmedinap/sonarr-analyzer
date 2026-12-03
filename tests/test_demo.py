"""
Tests for the public demo's made-up library (sonarr_analyzer.demo).
"""

import pandas as pd
import pytest

from sonarr_analyzer import config
from sonarr_analyzer.analysis import METRIC_PER_MINUTE, run_analysis
from sonarr_analyzer.demo import FakeSonarr, make_library

N = 600


@pytest.fixture(scope="module")
def library():
    return make_library(N, seed=7)


@pytest.fixture(scope="module")
def result(library):
    return run_analysis(FakeSonarr(library, disk_total_gb=30_000, other_gb=4_000))


def test_demo_mode_is_off_unless_set(monkeypatch):
    monkeypatch.delenv("SONARR_ANALYZER_DEMO", raising=False)
    assert not config.demo_enabled()
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "0")
    assert not config.demo_enabled()
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    assert config.demo_enabled()


def test_runs_through_the_real_analysis(result):
    assert result.failed_series == []
    assert len(result.analysis_df) == N
    assert result.stats["metric"] == METRIC_PER_MINUTE
    assert result.stats["outlier_count"] > 0
    assert result.candidate_count > 0 and result.recoverable_gb > 0
    library_gb = result.analysis_df["total_size_gb"].sum()
    assert result.disk.total_gb == pytest.approx(30_000)
    assert result.disk.free_gb == pytest.approx(30_000 - 4_000 - library_gb)


def test_series_statistics_match_their_files(library):
    fake = FakeSonarr(library, disk_total_gb=30_000, other_gb=0)
    for s in fake.get_series()[:20]:
        files = fake.get_episode_files(s["id"])
        assert s["statistics"]["episodeFileCount"] == len(files)
        assert s["statistics"]["sizeOnDisk"] == sum(f["size"] for f in files)


def _shares(values: pd.Series, bins, labels) -> dict:
    return pd.cut(values, bins, labels=labels).value_counts(normalize=True).to_dict()


def _close(actual: dict, expected: dict, tol: float = 0.10) -> None:
    for key, share in expected.items():
        assert actual.get(key, 0) == pytest.approx(share, abs=tol), key


def test_shape_follows_the_calibration(result):
    df = result.analysis_df
    _close(
        df["primary_codec"].value_counts(normalize=True).to_dict(),
        {"HEVC": 0.655, "H.264": 0.31, "AV1": 0.03, "XviD": 0.005},
    )
    _close(df["status"].value_counts(normalize=True).to_dict(), {"continuing": 0.25, "ended": 0.75})
    _close(
        _shares(df["episode_count"], [0, 10, 25, 60, 150, 10_000], list("abcde")),
        {"a": 0.365, "b": 0.335, "c": 0.175, "d": 0.085, "e": 0.04},
    )
    _close(
        _shares(df["mb_per_min"], [0, 5, 10, 20, 40, 10_000], list("abcde")),
        {"a": 0.025, "b": 0.155, "c": 0.515, "d": 0.24, "e": 0.065},
    )
    runtime = (df["total_minutes"] / df["episode_count"]).mean()
    assert 36 <= runtime <= 46


def test_titles_are_unique(library):
    titles = [s.title for s in library]
    assert len(set(titles)) == len(titles)


def test_same_seed_same_library():
    a = FakeSonarr(make_library(50, seed=3), disk_total_gb=1000, other_gb=0)
    b = FakeSonarr(make_library(50, seed=3), disk_total_gb=1000, other_gb=0)
    c = FakeSonarr(make_library(50, seed=4), disk_total_gb=1000, other_gb=0)
    assert a.get_series() == b.get_series()
    assert a.get_episode_files(1) == b.get_episode_files(1)
    assert a.get_series() != c.get_series()
