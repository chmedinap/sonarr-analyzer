"""
Which series the Dashboard lists (re-encode candidates, outliers, changes) and in what
order, without any UI. The web tables format these rows and the mobile API serialises them.
"""

from typing import Optional

import pandas as pd

from sonarr_analyzer.analysis import METRIC_PER_EPISODE, MIN_CANDIDATE_SAVING_GB
from sonarr_analyzer.media import EFFICIENT_CODECS
from sonarr_analyzer.overview import change_status


def fmt_size(gb: Optional[float], signed: bool = False) -> str:
    """GB under 1 TB, TB above (1 TB = 1024 GB, as the rest of the app)."""
    if gb is None or pd.isna(gb):
        return "—"
    # ASCII "-": st.metric reads the delta's sign from its first character
    sign = "+" if signed and gb > 0 else ("-" if gb < 0 else "")
    value = abs(gb)
    if value >= 1024:
        text = f"{value / 1024:.2f} TB"
    else:
        text = f"{value:.0f} GB" if value >= 10 else f"{value:.1f} GB"
    return f"{sign}{text}"


def _title_col(df: pd.DataFrame) -> str:
    return "series_title" if "series_title" in df else "title"


def candidates(df: Optional[pd.DataFrame], limit: Optional[int] = None) -> pd.DataFrame:
    """Series worth re-encoding, biggest saving first (adds `title`). Empty without savings data."""
    if df is None or "potential_savings_gb" not in df:
        return pd.DataFrame()
    c = df[df["potential_savings_gb"].fillna(0) >= MIN_CANDIDATE_SAVING_GB]
    c = c.sort_values("potential_savings_gb", ascending=False)
    if limit:
        c = c.head(limit)
    return c.assign(title=c[_title_col(c)])


def outliers(
    df: Optional[pd.DataFrame], metric: str, mean_value: Optional[float] = None, limit=None
) -> pd.DataFrame:
    """
    Outliers by z-score with why they are large: an old codec (re-encode) or a high
    bitrate. Adds `metric` (the column actually used), `value`, `times_avg`, `kind`, `why`.
    """
    if df is None or len(df) == 0:
        return pd.DataFrame()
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

    o = o.assign(
        title=o[_title_col(o)],
        codec=codec,
        metric=metric,
        value=o[metric],
        times_avg=o[metric] / mean_value,
        kind=efficient.map({True: "High bitrate", False: "Old codec"}),
        why=[why(i) for i in o.index],
    )
    return o


def changes(comparison: Optional[pd.DataFrame], limit: Optional[int] = None) -> pd.DataFrame:
    """Series that changed between two analyses (`change`: New/Removed/Grown/Shrunk),
    largest size change first."""
    if comparison is None or len(comparison) == 0:
        return pd.DataFrame()
    c = comparison.copy()
    c["change"] = c.apply(change_status, axis=1)
    c = c[c["change"] != "Unchanged"]
    c = c.reindex(c["size_change_gb"].abs().sort_values(ascending=False).index)
    return c.head(limit) if limit else c
