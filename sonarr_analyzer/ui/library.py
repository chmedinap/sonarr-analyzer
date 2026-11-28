"""
Library-level views shared by the Dashboard and Analysis pages: the 7-metric strip and
the candidates / outliers / changes tables.
"""

from typing import Dict, List, Optional

import pandas as pd

from sonarr_analyzer import dashboard
from sonarr_analyzer.analysis import METRIC_LABELS, METRIC_PER_EPISODE, METRIC_UNITS
from sonarr_analyzer.overview import Overview
from sonarr_analyzer.storage import HistoryDatabase
from sonarr_analyzer.ui.components import fmt_month, fmt_months, fmt_size, signed_int

RUNWAY_HELP = (
    "When the free space of the disks holding the library runs out at the current growth "
    "rate. Needs at least 3 analyses spanning more than a day."
)


def library_metrics(ov: Overview) -> List[Dict]:
    """Series, Episodes, Storage, Free disk, Runway, Recoverable, Outliers."""
    latest = ov.latest or {}
    storage_change = ov.delta("total_storage_gb")
    metrics = [
        {
            "label": "Series",
            "value": f"{int(latest.get('total_series', 0)):,}",
            "delta": signed_int(ov.delta("total_series")),
        },
        {
            "label": "Episodes",
            "value": f"{int(latest.get('total_episodes', 0)):,}",
            "delta": signed_int(ov.delta("total_episodes")),
        },
        {
            "label": "Storage",
            "value": fmt_size(latest.get("total_storage_gb")),
            "delta": fmt_size(storage_change, signed=True) if storage_change is not None else None,
            "delta_color": "inverse",
        },
        {
            "label": "Free disk",
            "value": fmt_size(ov.free_gb),
            "delta": f"of {fmt_size(ov.total_gb)}" if ov.total_gb else None,
            "help": "Free space of the disks that hold the library's root folders",
        },
    ]

    runway = ov.runway
    if runway is not None:
        metrics.append(
            {
                "label": "Runway",
                "value": fmt_months(runway.days),
                "delta": fmt_month(runway.date),
                "delta_color": "orange",
                "help": RUNWAY_HELP,
            }
        )
    elif ov.trend is not None and ov.free_gb is not None:
        metrics.append({"label": "Runway", "value": "Not growing", "help": RUNWAY_HELP})
    else:
        metrics.append({"label": "Runway", "value": "—", "help": RUNWAY_HELP})

    recoverable, count = ov.recoverable_gb, ov.candidate_count
    metrics.append(
        {
            "label": "Recoverable",
            "value": fmt_size(recoverable),
            "delta": f"{count} series" if count else None,
            "delta_color": "green",
            "help": "Estimated space freed by re-encoding H.264 and older series to HEVC",
        }
    )
    outlier_change = ov.delta("outlier_count")
    metrics.append(
        {
            "label": "Outliers",
            "value": f"{int(latest.get('outlier_count', 0))}",
            "delta": signed_int(outlier_change) if outlier_change else None,
            "delta_color": "inverse",
        }
    )
    return metrics


def latest_full_analysis(db: HistoryDatabase, user_id: int, instance: str, ov: Overview):
    """Per-series rows of the newest full analysis (fast ones carry no codec/savings)."""
    if not ov.latest_full:
        return None
    return db.load_analysis(user_id, ov.latest_full["analysis_date"], instance)


def candidates_table(df: Optional[pd.DataFrame], limit: Optional[int] = None) -> pd.DataFrame:
    columns = ["Series", "Codec", "Quality", "Size (GB)", "MB/min", "Target MB/min", "Saving (GB)"]
    c = dashboard.candidates(df, limit)
    if len(c) == 0:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(
        {
            "Series": c["title"],
            "Codec": c.get("primary_codec", "Unknown"),
            "Quality": c.get("primary_quality", "Unknown"),
            "Size (GB)": c["total_size_gb"].round(1),
            "MB/min": c.get("mb_per_min", pd.Series(dtype=float)).round(1),
            "Target MB/min": c.get("target_mb_per_min", pd.Series(dtype=float)).round(1),
            "Saving (GB)": c["potential_savings_gb"].round(1),
        }
    )


def outliers_table(
    df: Optional[pd.DataFrame], metric: str, mean_value: Optional[float] = None, limit=None
) -> pd.DataFrame:
    """Outliers with why they are large: an old codec (re-encode) or a high bitrate."""
    unit = METRIC_UNITS.get(metric, METRIC_UNITS[METRIC_PER_EPISODE])
    columns = ["Series", "Codec", unit, "× avg", "Z", "Kind", "Why"]
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=columns)
    o = dashboard.outliers(df, metric, mean_value, limit)
    return pd.DataFrame(
        {
            "Series": o["title"],
            "Codec": o["codec"],
            unit: o["value"].round(1),
            "× avg": o["times_avg"].round(1),
            "Z": o["z_score"].round(2),
            "Kind": o["kind"],
            "Why": o["why"],
        }
    )


def changes_table(comparison: Optional[pd.DataFrame], limit: Optional[int] = None) -> pd.DataFrame:
    columns = ["Series", "Status", "Δ Size", "Δ Episodes"]
    c = dashboard.changes(comparison, limit)
    if len(c) == 0:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(
        {
            "Series": c["series_title"],
            "Status": c["change"],
            "Δ Size": c["size_change_gb"].map(lambda v: fmt_size(v, signed=True)),
            "Δ Episodes": c["episodes_change"].map(lambda v: f"{int(v):+d}"),
        }
    )


def metric_label(metric: str) -> str:
    return METRIC_LABELS.get(metric, METRIC_LABELS[METRIC_PER_EPISODE])
