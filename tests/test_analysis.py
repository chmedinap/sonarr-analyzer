"""
Tests for the Streamlit-free analysis pipeline.
"""

import threading

import numpy as np
import pandas as pd
import pytest

from sonarr_analyzer.analysis import (
    METRIC_PER_EPISODE,
    METRIC_PER_MINUTE,
    MODE_FAST,
    choose_metric,
    compute_metrics,
    detect_outliers,
    estimate_savings,
    run_analysis,
)
from sonarr_analyzer.sonarr_client import SonarrError

MB = 1024**2


class FakeClient:
    """
    Stands in for SonarrClient. `files` maps series id -> list of sizes in MB;
    `media` optionally maps series id -> (videoCodec, runTime, resolution).
    """

    def __init__(self, series, files, failing=(), media=None):
        self.series = series
        self.files = files
        self.media = media or {}
        self.failing = set(failing)
        self.calls = 0
        self._lock = threading.Lock()

    def get_series(self):
        return self.series

    def get_episode_files(self, series_id):
        with self._lock:
            self.calls += 1
        if series_id in self.failing:
            raise SonarrError("boom")
        codec, runtime, resolution = self.media.get(series_id, (None, None, 1080))
        return [
            {
                "id": series_id * 100 + i,
                "seriesId": series_id,
                "size": size * MB,
                "quality": {"quality": {"name": f"HDTV-{resolution}p", "resolution": resolution}},
                "mediaInfo": {"videoCodec": codec, "runTime": runtime} if codec else None,
                "relativePath": f"S01E{i:02d}.mkv",
                "seasonNumber": 1,
            }
            for i, size in enumerate(self.files.get(series_id, []))
        ]


def _series(*ids):
    return [{"id": i, "title": f"Show {i}", "year": 2020, "status": "continuing"} for i in ids]


def test_compute_metrics_aggregates_per_series():
    series_df = pd.DataFrame({"series_id": [1, 2], "title": ["A", "B"]})
    files = pd.DataFrame(
        {
            "episode_file_id": [1, 2, 3],
            "series_id": [1, 1, 2],
            "size_bytes": [100 * MB, 300 * MB, 50 * MB],
            "quality": ["HD", "HD", "SD"],
        }
    )
    df = compute_metrics(series_df, files).set_index("series_id")
    assert df.loc[1, "episode_count"] == 2
    assert df.loc[1, "avg_size_mb"] == pytest.approx(200)
    assert df.loc[2, "primary_quality"] == "SD"


def test_compute_metrics_drops_series_without_files():
    series_df = pd.DataFrame({"series_id": [1, 2], "title": ["A", "B"]})
    files = pd.DataFrame(
        {"episode_file_id": [1], "series_id": [1], "size_bytes": [MB], "quality": ["HD"]}
    )
    assert compute_metrics(series_df, files)["series_id"].tolist() == [1]


def _old_mode_or(values, default):
    """compute_metrics' per-group mode before 0.9.1 (Series.mode: ties go to the smallest)."""
    values = values.dropna()
    values = values[values != default]
    return values.mode().iloc[0] if len(values) else default


def test_primary_values_match_the_per_group_mode():
    rng = np.random.default_rng(5)
    n = 3000
    files = pd.DataFrame(
        {
            "episode_file_id": range(n),
            "series_id": rng.integers(1, 200, n),
            "size_bytes": rng.integers(100, 2000, n) * MB,
            "quality": rng.choice(["HDTV-720p", "WEBDL-1080p", "Bluray-2160p", "Unknown", None], n),
            "video_codec": rng.choice(["HEVC", "H.264", "AV1", "Unknown", None], n),
            "quality_resolution": rng.choice([480, 720, 1080, 2160, 0], n),
        }
    )
    files.loc[files["series_id"] == 7, "video_codec"] = "Unknown"  # nothing known: default
    series_df = pd.DataFrame({"series_id": range(1, 200), "title": "x"})
    df = compute_metrics(series_df, files).set_index("series_id")
    by = files.groupby("series_id")
    for col, out, default in (
        ("quality", "primary_quality", "Unknown"),
        ("video_codec", "primary_codec", "Unknown"),
        ("quality_resolution", "primary_resolution", 0),
    ):
        expected = by[col].agg(lambda x, d=default: _old_mode_or(x, d))
        assert df[out].tolist() == expected.loc[df.index].tolist(), col
    assert df.loc[7, "primary_codec"] == "Unknown"


def test_detect_outliers_single_series_has_no_nan():
    df, stats = detect_outliers(pd.DataFrame({"avg_size_mb": [500.0]}))
    assert stats["std"] == 0.0
    assert not df["is_outlier"].any()
    assert df["z_score"].iloc[0] == 0


def test_detect_outliers_flags_large_series():
    sizes = [100.0] * 10 + [1000.0]
    df, stats = detect_outliers(pd.DataFrame({"avg_size_mb": sizes}), z_threshold=2.0)
    assert df["is_outlier"].tolist() == [False] * 10 + [True]
    assert stats["outlier_count"] == 1


def test_detect_outliers_absolute_threshold():
    df, _ = detect_outliers(pd.DataFrame({"avg_size_mb": [100.0, 110.0]}), absolute_threshold=105)
    assert df["is_outlier"].tolist() == [False, True]


def test_detect_outliers_does_not_mutate_input():
    original = pd.DataFrame({"avg_size_mb": [1.0, 2.0]})
    detect_outliers(original)
    assert list(original.columns) == ["avg_size_mb"]


def test_run_analysis_end_to_end():
    client = FakeClient(_series(1, 2, 3), {1: [100, 100], 2: [200], 3: []})
    progress = []
    result = run_analysis(
        client, max_workers=3, progress_cb=lambda d, t, _: progress.append((d, t))
    )

    assert result.total_series == 3
    assert sorted(result.analysis_df["series_id"]) == [1, 2]
    assert len(result.episodefile_df) == 3
    assert result.failed_series == []
    assert client.calls == 3
    assert sorted(progress) == [(1, 3), (2, 3), (3, 3)]


def test_run_analysis_reports_failed_series():
    series = _series(1, 2) + [{"title": "No Id"}]
    result = run_analysis(FakeClient(series, {1: [100], 2: [100]}, failing={2}))
    assert result.failed_series == ["No Id", "Show 2"]
    assert result.analysis_df["series_id"].tolist() == [1]


def test_run_analysis_empty_library_raises():
    with pytest.raises(SonarrError, match="No series"):
        run_analysis(FakeClient([], {}))


def test_run_analysis_without_files_raises():
    with pytest.raises(SonarrError, match="No episode files"):
        run_analysis(FakeClient(_series(1), {}))


# --- Per-minute metrics, codec and savings -------------------------------------


def _media_library():
    """
    Ten 22-minute HEVC series at ~10 MB/min, one 60-minute HEVC drama at the same
    rate (large per episode, normal per minute) and one 22-minute H.264 series at
    40 MB/min (a genuine outlier).
    """
    series = _series(*range(1, 13))
    files = {i: [220] * 4 for i in range(1, 11)}
    media = {i: ("x265", "22:00", 1080) for i in range(1, 11)}
    files[11], media[11] = [600] * 4, ("h265", "1:00:00", 1080)
    files[12], media[12] = [880] * 4, ("x264", "22:00", 1080)
    return FakeClient(series, files, media=media)


def test_mb_per_minute_and_codec_per_series():
    df = run_analysis(_media_library()).analysis_df.set_index("series_id")
    assert df.loc[1, "mb_per_min"] == pytest.approx(10)
    assert df.loc[11, "mb_per_min"] == pytest.approx(10)
    assert df.loc[12, "mb_per_min"] == pytest.approx(40)
    assert df.loc[11, "primary_codec"] == "HEVC"
    assert df.loc[12, "primary_codec"] == "H.264"
    assert df.loc[1, "primary_resolution"] == 1080


def test_long_episodes_are_not_outliers_per_minute():
    result = run_analysis(_media_library())
    assert result.stats["metric"] == METRIC_PER_MINUTE
    flagged = set(result.analysis_df[result.analysis_df.is_outlier]["series_id"])
    assert flagged == {12}

    per_episode = run_analysis(_media_library(), metric=METRIC_PER_EPISODE)
    flagged = set(per_episode.analysis_df[per_episode.analysis_df.is_outlier]["series_id"])
    assert 12 in flagged and per_episode.stats["metric"] == METRIC_PER_EPISODE


def test_choose_metric_needs_runtime_coverage():
    df = pd.DataFrame({"mb_per_min": [10.0, None, None]})
    assert choose_metric(df) == METRIC_PER_EPISODE
    assert choose_metric(pd.DataFrame({"mb_per_min": [10.0, 12.0, None]})) == METRIC_PER_MINUTE
    assert choose_metric(pd.DataFrame({"avg_size_mb": [1.0]})) == METRIC_PER_EPISODE


def test_series_without_runtime_are_never_flagged():
    df = pd.DataFrame({"mb_per_min": [10.0] * 10 + [100.0, None]})
    flagged, _ = detect_outliers(df, metric=METRIC_PER_MINUTE)
    assert flagged["is_outlier"].tolist() == [False] * 10 + [True, False]
    assert flagged["z_score"].iloc[-1] == 0


def test_savings_are_capped_at_half_the_current_size():
    df = run_analysis(_media_library()).analysis_df.reset_index(drop=True)
    savings = estimate_savings(df)
    row = df.index[df["series_id"] == 12][0]
    # HEVC peers sit at 10 MB/min, but HEVC rarely halves size more: target 40 * 0.5 = 20
    assert savings.loc[row, "target_mb_per_min"] == pytest.approx(20)
    assert "half the current size" in savings.loc[row, "target_basis"]
    assert savings.loc[row, "potential_savings_gb"] == pytest.approx((40 - 20) * 88 / 1024)


def test_savings_use_upper_quartile_of_hevc_peers():
    series = _series(*range(1, 6))
    files = {1: [220] * 4, 2: [264] * 4, 3: [308] * 4, 4: [352] * 4, 5: [440] * 4}
    media = {i: ("x265", "22:00", 1080) for i in range(1, 5)}  # HEVC at 10, 12, 14, 16 MB/min
    media[5] = ("x264", "22:00", 1080)  # H.264 at 20 MB/min
    df = run_analysis(FakeClient(series, files, media=media)).analysis_df.reset_index(drop=True)
    savings = estimate_savings(df)
    row = df.index[df["series_id"] == 5][0]
    assert savings.loc[row, "target_mb_per_min"] == pytest.approx(14.5)  # p75 of 10..16
    assert "upper quartile of HEVC/AV1 series at 1080p" == savings.loc[row, "target_basis"]


def test_efficient_codecs_get_no_saving():
    df = run_analysis(_media_library()).analysis_df.reset_index(drop=True)
    savings = estimate_savings(df)
    hevc = df.index[df["primary_codec"] == "HEVC"]
    assert (savings.loc[hevc, "potential_savings_gb"] == 0).all()
    assert savings.loc[hevc[0], "target_basis"] == "already HEVC"


def test_savings_need_runtimes():
    result = run_analysis(FakeClient(_series(1, 2), {1: [100, 100], 2: [300, 300]}))
    savings = estimate_savings(result.analysis_df)
    assert (savings["potential_savings_gb"] == 0).all()
    assert "full analysis" in savings["target_basis"].iloc[0]


# --- Fast mode and disk usage --------------------------------------------------


def test_fast_mode_uses_series_statistics_only():
    series = [
        {"id": 1, "title": "A", "statistics": {"episodeFileCount": 2, "sizeOnDisk": 200 * MB}},
        {"id": 2, "title": "B", "statistics": {"episodeFileCount": 0, "sizeOnDisk": 0}},
        {"id": 3, "title": "C", "statistics": {"episodeFileCount": 4, "sizeOnDisk": 800 * MB}},
    ]
    client = FakeClient(series, {})
    result = run_analysis(client, mode=MODE_FAST)

    assert client.calls == 0  # no per-series requests
    assert result.mode == MODE_FAST
    assert result.stats["metric"] == METRIC_PER_EPISODE
    df = result.analysis_df.set_index("series_id")
    assert list(df.index) == [1, 3]
    assert df.loc[3, "avg_size_mb"] == pytest.approx(200)
    assert len(result.episodefile_df) == 0


def test_fast_mode_ignores_per_minute_request():
    series = [{"id": 1, "title": "A", "statistics": {"episodeFileCount": 1, "sizeOnDisk": MB}}]
    result = run_analysis(FakeClient(series, {}), mode=MODE_FAST, metric=METRIC_PER_MINUTE)
    assert result.stats["metric"] == METRIC_PER_EPISODE


class DiskClient(FakeClient):
    def get_disk_space(self):
        return [
            {"path": "/", "freeSpace": 1, "totalSpace": 2},
            {"path": "/tv", "freeSpace": 30, "totalSpace": 80},
        ]

    def get_root_folders(self):
        return [{"path": "/tv/Shows"}]


def test_disk_usage_is_attached_to_result():
    result = run_analysis(DiskClient(_series(1), {1: [100]}))
    assert (result.disk.free_bytes, result.disk.total_bytes) == (30, 80)


def test_missing_disk_endpoints_do_not_fail_the_analysis():
    assert run_analysis(FakeClient(_series(1), {1: [100]})).disk is None
