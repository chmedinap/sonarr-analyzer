"""
Library-level views shared by the Dashboard and Analysis pages: the metric strip, the
forecast line, the stale-data warning and the candidates / outliers / changes tables.
"""

from datetime import datetime
from typing import Dict, List, Optional

import pandas as pd

from sonarr_analyzer import dashboard
from sonarr_analyzer.analysis import METRIC_PER_EPISODE, METRIC_UNITS
from sonarr_analyzer.forecast import DAYS_PER_MONTH
from sonarr_analyzer.overview import Overview
from sonarr_analyzer.storage import HistoryDatabase
from sonarr_analyzer.ui.components import fmt_every, fmt_month, fmt_months, fmt_size, signed_int

RUNWAY_HELP = (
    "When the free space of the disks holding the library runs out at the current growth "
    "rate, assuming the other data on those disks stays the same. Needs at least 3 analyses "
    "spanning more than a day."
)
UNSCHEDULED_STALE_DAYS = 30


def _reencode_gain_months(ov: Overview) -> Optional[float]:
    if ov.runway is None or ov.runway_with_reencode is None:
        return None
    return (ov.runway_with_reencode.days - ov.runway.days) / DAYS_PER_MONTH


def library_metrics(ov: Overview) -> List[Dict]:
    """The decision first: Runway, Free disk, Recoverable, then Storage and Outliers."""
    latest = ov.latest or {}

    runway = ov.runway
    if runway is not None:
        runway_metric = {
            "label": "Runway",
            "value": fmt_months(runway.days),
            "delta": fmt_month(runway.date),
            "delta_color": "orange",
        }
    elif ov.trend is not None and ov.free_gb is not None:
        runway_metric = {"label": "Runway", "value": "Not growing"}
    else:
        runway_metric = {"label": "Runway", "value": "—"}
    runway_metric["help"] = RUNWAY_HELP

    free_note = f"of {fmt_size(ov.total_gb)}" if ov.total_gb else None
    other_note = f"{fmt_size(ov.other_gb)} other data" if ov.other_gb is not None else None

    count, gain = ov.candidate_count, _reencode_gain_months(ov)
    recoverable_note = " · ".join(
        part
        for part in (
            f"{count} series" if count else None,
            f"+{gain:.0f} mo runway" if gain is not None and gain >= 0.5 else None,
        )
        if part
    )

    storage_change = ov.delta("total_storage_gb")
    return [
        runway_metric,
        {
            "label": "Free disk",
            "value": fmt_size(ov.free_gb),
            "delta": free_note,
            "description": other_note,
            "help": "Free space of the disks that hold the library's root folders. Other data "
            "on them counts against the runway too.",
        },
        {
            "label": "Recoverable",
            "value": fmt_size(ov.recoverable_gb),
            "delta": recoverable_note or None,
            "delta_color": "green",
            "help": "Estimated space freed by re-encoding H.264 and older series to HEVC, and "
            "how much longer the disks last with it",
        },
        {
            "label": "Storage",
            "value": fmt_size(latest.get("total_storage_gb")),
            "delta": fmt_size(storage_change, signed=True) if storage_change is not None else None,
            "delta_color": "inverse",
        },
        {
            "label": "Outliers",
            "value": f"{int(latest.get('outlier_count', 0))}",
            "delta": signed_int(ov.delta("outlier_count")),
            "delta_color": "inverse",
        },
    ]


def library_counts(ov: Overview) -> str:
    """'30 series · 1,960 episodes (+7)': context for the header, changes only when nonzero."""
    latest = ov.latest or {}

    def count(key: str, noun: str) -> str:
        change = signed_int(ov.delta(key))
        text = f"{int(latest.get(key, 0)):,} {noun}"
        return f"{text} ({change})" if change else text

    return f"{count('total_series', 'series')} · {count('total_episodes', 'episodes')}"


def forecast_line(ov: Overview) -> str:
    """'Disk full ≈ **Apr 2029** · re-encoding → **Aug 2032** (+41 mo) · +52 GB/mo'."""
    parts = []
    if ov.runway is not None:
        parts.append(f"Disk full ≈ **{fmt_month(ov.runway.date)}**")
        gain = _reencode_gain_months(ov)
        if gain is not None and gain >= 0.5:
            parts.append(
                f"re-encoding → **{fmt_month(ov.runway_with_reencode.date)}** (+{gain:.0f} mo)"
            )
    parts.append(f"{ov.trend.gb_per_month:+.0f} GB/mo")
    return " · ".join(parts)


def staleness_warning(ov: Overview, now: Optional[datetime] = None) -> Optional[str]:
    """Why the Dashboard's numbers may be out of date: a failed run, or missed runs."""
    if not ov.latest:
        return None
    sched = ov.schedule
    scheduled = bool(sched and sched.get("enabled"))
    if scheduled and sched.get("last_status") == "error":
        return f"The last scheduled analysis failed: {sched.get('last_error') or 'see Scheduler'}"
    age_h = (pd.Timestamp(now or datetime.now()) - pd.Timestamp(ov.latest["analysis_date"])) / (
        pd.Timedelta(hours=1)
    )
    age = f"{age_h:.0f} hours" if age_h < 48 else f"{int(age_h // 24)} days"
    if scheduled:
        hours = int(sched["frequency_hours"])
        if age_h > 2 * hours:
            return f"The latest analysis is {age} old, but the schedule runs {fmt_every(hours)}."
        return None
    if age_h > UNSCHEDULED_STALE_DAYS * 24:
        return f"The latest analysis is {age} old."
    return None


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
    if df is not None and metric not in df:
        metric = METRIC_PER_EPISODE  # same fallback as dashboard.outliers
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
