"""
Library-level views shared by the Dashboard and Analysis pages: the 7-metric strip and
the candidates / outliers / changes tables.
"""

from typing import Dict, List, Optional

import pandas as pd

from sonarr_analyzer.analysis import (
    METRIC_LABELS,
    METRIC_PER_EPISODE,
    METRIC_UNITS,
    MIN_CANDIDATE_SAVING_GB,
)
from sonarr_analyzer.media import EFFICIENT_CODECS
from sonarr_analyzer.overview import Overview, change_status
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
    if df is None or "potential_savings_gb" not in df:
        return pd.DataFrame(columns=columns)
    title_col = "series_title" if "series_title" in df else "title"
    c = df[df["potential_savings_gb"].fillna(0) >= MIN_CANDIDATE_SAVING_GB]
    c = c.sort_values("potential_savings_gb", ascending=False)
    if limit:
        c = c.head(limit)
    return pd.DataFrame(
        {
            "Series": c[title_col],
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
    title_col = "series_title" if "series_title" in df else "title"
    o = df[df["is_outlier"]].sort_values("z_score", ascending=False)
    if limit:
        o = o.head(limit)
    if metric not in o:
        metric = METRIC_PER_EPISODE
    mean_value = mean_value or float(df[metric].mean() or 1)
    codec = o.get("primary_codec", pd.Series("Unknown", index=o.index)).fillna("Unknown")
    saving = o.get("potential_savings_gb", pd.Series(0.0, index=o.index)).fillna(0)
    efficient = codec.isin(EFFICIENT_CODECS)

    def why(i) -> str:
        if efficient[i]:
            return f"Already {codec[i]} — shrinking costs quality"
        if saving[i] >= 0.1:
            return f"Re-encode to HEVC frees ~{fmt_size(saving[i])}"
        if codec[i] == "Unknown":
            return "Codec unknown — run a full analysis"
        return "Close to the reference size"

    return pd.DataFrame(
        {
            "Series": o[title_col],
            "Codec": codec,
            unit: o[metric].round(1),
            "× avg": (o[metric] / mean_value).round(1),
            "Z": o["z_score"].round(2),
            "Kind": efficient.map({True: "High bitrate", False: "Old codec"}),
            "Why": [why(i) for i in o.index],
        }
    )


def changes_table(comparison: Optional[pd.DataFrame], limit: Optional[int] = None) -> pd.DataFrame:
    columns = ["Series", "Status", "Δ Size", "Δ Episodes"]
    if comparison is None or len(comparison) == 0:
        return pd.DataFrame(columns=columns)
    c = comparison.copy()
    c["Status"] = c.apply(change_status, axis=1)
    c = c[c["Status"] != "Unchanged"]
    c = c.reindex(c["size_change_gb"].abs().sort_values(ascending=False).index)
    if limit:
        c = c.head(limit)
    return pd.DataFrame(
        {
            "Series": c["series_title"],
            "Status": c["Status"],
            "Δ Size": c["size_change_gb"].map(lambda v: fmt_size(v, signed=True)),
            "Δ Episodes": c["episodes_change"].map(lambda v: f"{int(v):+d}"),
        }
    )


def metric_label(metric: str) -> str:
    return METRIC_LABELS.get(metric, METRIC_LABELS[METRIC_PER_EPISODE])
