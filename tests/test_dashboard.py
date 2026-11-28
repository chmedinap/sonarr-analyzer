"""
Dashboard selection (sonarr_analyzer.dashboard) and the web tables built on it.

The table tests pin the web output exactly: the API and the web share the selection,
so these must not change when the selection moves out of the UI layer.
"""

import subprocess
import sys
from pathlib import Path

import pandas as pd

from sonarr_analyzer import dashboard
from sonarr_analyzer.ui.library import candidates_table, changes_table, outliers_table

NAN = float("nan")
ROOT = Path(__file__).parent.parent


def _analysis():
    """Per-series rows as HistoryDatabase.load_analysis returns them."""
    return pd.DataFrame(
        {
            "series_id": [1, 2, 3, 4, 5, 6],
            "series_title": ["Alpha", "Beta", "Gamma", "Delta", "Eps", "Zeta"],
            "primary_codec": ["H.264", "HEVC", "H.264", "Unknown", "H.264", "H.264"],
            "primary_quality": [
                "Bluray-1080p",
                "WEBDL-2160p",
                "HDTV-720p",
                "Unknown",
                "SD",
                "WEBDL-1080p",
            ],
            "total_size_gb": [120.44, 300.0, 5.0, 80.0, 20.0, 50.0],
            "avg_size_mb": [3010.0, 9000.0, 400.0, 2500.0, 900.0, 1200.0],
            "mb_per_min": [18.24, 40.2, 10.0, 20.0, 12.0, 11.56],
            "target_mb_per_min": [9.06, NAN, 9.0, NAN, 11.0, 8.0],
            "potential_savings_gb": [60.12, 0.0, 0.5, NAN, 0.05, 10.0],
            "z_score": [2.5, 3.4, 0.1, 2.2, 2.0, 0.3],
            "is_outlier": [True, True, False, True, True, False],
        }
    )


def _comparison():
    """Rows as HistoryDatabase.compare_dates returns them (relevant columns)."""
    return pd.DataFrame(
        {
            "series_id": [1, 2, 3, 4, 5],
            "series_title": ["A", "B", "C", "D", "E"],
            "status": ["existing", "existing", "new", "removed", "existing"],
            "size_change_gb": [12.0, 0.0, 5.0, -30.0, -2.5],
            "episodes_change": [4, 0, 10, -20, 0],
        }
    )


# --- web tables (pinned output) ---------------------------------------------------------


def test_candidates_table_output():
    assert candidates_table(_analysis()).to_dict("records") == [
        {
            "Series": "Alpha",
            "Codec": "H.264",
            "Quality": "Bluray-1080p",
            "Size (GB)": 120.4,
            "MB/min": 18.2,
            "Target MB/min": 9.1,
            "Saving (GB)": 60.1,
        },
        {
            "Series": "Zeta",
            "Codec": "H.264",
            "Quality": "WEBDL-1080p",
            "Size (GB)": 50.0,
            "MB/min": 11.6,
            "Target MB/min": 8.0,
            "Saving (GB)": 10.0,
        },
    ]


def test_candidates_table_limit_and_missing_savings():
    assert list(candidates_table(_analysis(), limit=1)["Series"]) == ["Alpha"]
    no_savings = _analysis().drop(columns="potential_savings_gb")
    assert len(candidates_table(no_savings)) == 0
    assert len(candidates_table(None)) == 0


def test_outliers_table_output():
    table = outliers_table(_analysis(), "mb_per_min")
    assert list(table.columns) == ["Series", "Codec", "MB/min", "× avg", "Z", "Kind", "Why"]
    assert table.to_dict("records") == [
        {
            "Series": "Beta",
            "Codec": "HEVC",
            "MB/min": 40.2,
            "× avg": 2.2,
            "Z": 3.4,
            "Kind": "High bitrate",
            "Why": "Already HEVC — shrinking costs quality",
        },
        {
            "Series": "Alpha",
            "Codec": "H.264",
            "MB/min": 18.2,
            "× avg": 1.0,
            "Z": 2.5,
            "Kind": "Old codec",
            "Why": "Re-encode to HEVC frees ~60 GB",
        },
        {
            "Series": "Delta",
            "Codec": "Unknown",
            "MB/min": 20.0,
            "× avg": 1.1,
            "Z": 2.2,
            "Kind": "Old codec",
            "Why": "Codec unknown — run a full analysis",
        },
        {
            "Series": "Eps",
            "Codec": "H.264",
            "MB/min": 12.0,
            "× avg": 0.6,
            "Z": 2.0,
            "Kind": "Old codec",
            "Why": "Close to the reference size",
        },
    ]


def test_outliers_table_falls_back_to_per_episode_and_uses_given_mean():
    table = outliers_table(_analysis().drop(columns="mb_per_min"), "mb_per_min", 3000.0, limit=1)
    # Current behaviour: the unit header is picked before the fallback, so it still reads
    # MB/min while the values are MB per episode (pinned here; fixing it is a separate change)
    assert list(table.columns) == ["Series", "Codec", "MB/min", "× avg", "Z", "Kind", "Why"]
    assert table.to_dict("records")[0]["× avg"] == 3.0
    assert len(outliers_table(None, "mb_per_min")) == 0


def test_changes_table_output():
    assert changes_table(_comparison()).to_dict("records") == [
        {"Series": "D", "Status": "Removed", "Δ Size": "-30 GB", "Δ Episodes": "-20"},
        {"Series": "A", "Status": "Grown", "Δ Size": "+12 GB", "Δ Episodes": "+4"},
        {"Series": "C", "Status": "New", "Δ Size": "+5.0 GB", "Δ Episodes": "+10"},
        {"Series": "E", "Status": "Shrunk", "Δ Size": "-2.5 GB", "Δ Episodes": "+0"},
    ]
    assert list(changes_table(_comparison(), limit=2)["Series"]) == ["D", "A"]
    assert len(changes_table(None)) == 0


# --- selection without Streamlit ---------------------------------------------------------


def test_candidates_keep_raw_values_sorted_by_saving():
    rows = dashboard.candidates(_analysis())
    assert list(rows["series_id"]) == [1, 6]
    assert rows.iloc[0]["potential_savings_gb"] == 60.12


def test_outliers_carry_kind_why_and_metric():
    rows = dashboard.outliers(_analysis(), "mb_per_min")
    assert list(rows["series_id"]) == [2, 1, 4, 5]
    assert rows.iloc[0]["metric"] == "mb_per_min"
    assert rows.iloc[0]["value"] == 40.2
    assert rows.iloc[1]["kind"] == "Old codec"
    assert rows.iloc[1]["why"] == "Re-encode to HEVC frees ~60 GB"


def test_changes_skip_unchanged_and_sort_by_size():
    rows = dashboard.changes(_comparison())
    assert list(rows["series_title"]) == ["D", "A", "C", "E"]
    assert list(rows["change"]) == ["Removed", "Grown", "New", "Shrunk"]


def test_dashboard_module_does_not_import_streamlit():
    code = "import sys, sonarr_analyzer.dashboard; print('streamlit' in sys.modules)"
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=ROOT
    )
    assert out.stdout.strip() == "False"
