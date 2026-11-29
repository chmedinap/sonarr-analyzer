"""
Library overview for one user + instance, built from saved history only (no live
Sonarr call): latest numbers, deltas, disk runway and re-encode savings. Shared by the
dashboard, the sidebar and the history page.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional

import pandas as pd

from sonarr_analyzer.forecast import Runway, StorageTrend, fit_storage_trend
from sonarr_analyzer.storage import HistoryDatabase


@dataclass
class Overview:
    dates: List[str]  # newest first
    trends: pd.DataFrame  # analysis_summary rows, oldest first
    latest: Optional[Dict]
    previous: Optional[Dict]
    latest_full: Optional[Dict]  # newest full analysis (fast ones have no codec/savings)
    trend: Optional[StorageTrend]
    free_gb: Optional[float]
    total_gb: Optional[float]
    runway: Optional[Runway]
    runway_with_reencode: Optional[Runway]
    schedule: Optional[Dict]

    @property
    def has_data(self) -> bool:
        return bool(self.dates)

    @property
    def recoverable_gb(self) -> Optional[float]:
        return _value(self.latest_full, "recoverable_gb")

    @property
    def other_gb(self) -> Optional[float]:
        """Space on the library's disks taken by other data (it shrinks the runway's
        capacity); None when unknown or under 1% of the disks."""
        storage = _value(self.latest, "total_storage_gb")
        if self.total_gb is None or self.free_gb is None or storage is None:
            return None
        other = self.total_gb - self.free_gb - storage
        return other if other > 0.01 * self.total_gb else None

    @property
    def candidate_count(self) -> Optional[int]:
        value = _value(self.latest_full, "candidate_count")
        return int(value) if value is not None else None

    def delta(self, key: str) -> Optional[float]:
        """latest[key] - previous[key], or None when either is missing."""
        a, b = _value(self.latest, key), _value(self.previous, key)
        return None if a is None or b is None else a - b


def _value(row: Optional[Dict], key: str):
    if not row:
        return None
    value = row.get(key)
    return None if value is None or pd.isna(value) else value


def load_overview(db: HistoryDatabase, user_id: int, instance_name: str) -> Overview:
    dates = db.get_analysis_dates(user_id, instance_name)
    trends = db.get_global_trends(user_id, instance_name)
    if trends is None:
        trends = pd.DataFrame()
    records = trends.sort_values("analysis_date").to_dict("records") if len(trends) else []

    latest = records[-1] if records else None
    previous = records[-2] if len(records) >= 2 else None
    full = [r for r in records if r.get("mode", "full") == "full"]
    with_disk = [r for r in records if _value(r, "disk_free_gb") is not None]

    trend = (
        fit_storage_trend(trends["analysis_date"], trends["total_storage_gb"])
        if len(trends)
        else None
    )
    free_gb = _value(with_disk[-1], "disk_free_gb") if with_disk else None
    total_gb = _value(with_disk[-1], "disk_total_gb") if with_disk else None
    latest_full = full[-1] if full else None

    runway = runway_with_reencode = None
    if trend is not None and free_gb is not None:
        runway = trend.runway(free_gb)
        recoverable = _value(latest_full, "recoverable_gb")
        if runway is not None and recoverable:
            runway_with_reencode = trend.runway(free_gb + recoverable)

    return Overview(
        dates=dates,
        trends=trends,
        latest=latest,
        previous=previous,
        latest_full=latest_full,
        trend=trend,
        free_gb=free_gb,
        total_gb=total_gb,
        runway=runway,
        runway_with_reencode=runway_with_reencode,
        schedule=db.get_schedule(user_id, instance_name),
    )


def change_status(row: pd.Series) -> str:
    """Status of a series between two analyses, from compare_dates rows."""
    if row["status"] == "new":
        return "New"
    if row["status"] == "removed":
        return "Removed"
    if row["size_change_gb"] > 0:
        return "Grown"
    if row["size_change_gb"] < 0:
        return "Shrunk"
    return "Unchanged"
