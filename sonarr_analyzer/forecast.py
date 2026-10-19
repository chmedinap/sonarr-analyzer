"""
Storage growth forecast: a linear trend fitted on real elapsed time, so irregularly
spaced analyses (a manual run here, a weekly schedule there) weigh correctly.
"""

from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np
import pandas as pd

MIN_POINTS = 3
MIN_SPAN_DAYS = 1.0
DAYS_PER_MONTH = 365.25 / 12


@dataclass
class Runway:
    """When free space runs out: best estimate plus the likely range (trend ± 2σ)."""

    date: pd.Timestamp
    earliest: pd.Timestamp
    latest: pd.Timestamp
    days: float

    @property
    def months(self) -> float:
        return self.days / DAYS_PER_MONTH


@dataclass
class StorageTrend:
    start: pd.Timestamp
    slope_gb_per_day: float
    intercept_gb: float
    residual_std_gb: float
    last_date: pd.Timestamp
    last_value_gb: float
    r_squared: float = float("nan")

    @property
    def gb_per_month(self) -> float:
        return self.slope_gb_per_day * DAYS_PER_MONTH

    def predict(self, when) -> np.ndarray:
        """Predicted storage (GB) at one or more timestamps."""
        days = (pd.to_datetime(when) - self.start) / pd.Timedelta(days=1)
        return self.intercept_gb + self.slope_gb_per_day * np.asarray(days, dtype=float)

    def date_reaching(self, target_gb: float) -> Optional[pd.Timestamp]:
        """When the trend line crosses `target_gb`, or None if storage is not growing."""
        if self.slope_gb_per_day <= 0:
            return None
        days = (target_gb - self.intercept_gb) / self.slope_gb_per_day
        return self.start + pd.Timedelta(days=days)

    def date_free_space_runs_out(self, free_gb: float) -> Optional[pd.Timestamp]:
        """
        When `free_gb` (measured at the last analysis) is used up at the current growth
        rate, or None if storage is not growing.
        """
        if self.slope_gb_per_day <= 0:
            return None
        return self.last_date + pd.Timedelta(days=free_gb / self.slope_gb_per_day)

    def runway(self, free_gb: float) -> Optional[Runway]:
        """
        Time until `free_gb` (measured at the last analysis) runs out, with a likely
        range: the ±2σ band around the trend reaching capacity earlier or later.
        None if storage is not growing.
        """
        if self.slope_gb_per_day <= 0:
            return None
        band = 2 * self.residual_std_gb
        days = free_gb / self.slope_gb_per_day

        def at(gb: float) -> pd.Timestamp:
            return self.last_date + pd.Timedelta(days=max(gb, 0.0) / self.slope_gb_per_day)

        return Runway(
            date=at(free_gb), earliest=at(free_gb - band), latest=at(free_gb + band), days=days
        )


def fit_storage_trend(dates: Sequence, sizes_gb: Sequence[float]) -> Optional[StorageTrend]:
    """
    Fit a linear trend of storage over time. Returns None with fewer than MIN_POINTS
    analyses or when they span less than MIN_SPAN_DAYS (no meaningful time axis).
    """
    df = pd.DataFrame({"date": pd.to_datetime(list(dates)), "gb": list(sizes_gb)})
    df = df.sort_values("date")
    if len(df) < MIN_POINTS:
        return None
    start = df["date"].iloc[0]
    days = ((df["date"] - start) / pd.Timedelta(days=1)).to_numpy(dtype=float)
    if days[-1] < MIN_SPAN_DAYS:
        return None

    y = df["gb"].to_numpy(dtype=float)
    slope, intercept = np.polyfit(days, y, deg=1)
    residuals = y - (intercept + slope * days)
    dof = len(y) - 2
    residual_std = float(np.sqrt((residuals**2).sum() / dof)) if dof > 0 else 0.0
    total_ss = float(((y - y.mean()) ** 2).sum())
    r_squared = 1 - float((residuals**2).sum()) / total_ss if total_ss > 0 else float("nan")

    return StorageTrend(
        start=start,
        slope_gb_per_day=float(slope),
        intercept_gb=float(intercept),
        residual_std_gb=residual_std,
        last_date=df["date"].iloc[-1],
        last_value_gb=float(y[-1]),
        r_squared=r_squared,
    )
