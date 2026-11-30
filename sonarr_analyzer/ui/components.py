"""
Building blocks shared by the pages: formatting, the metric strip, status pills in
tables, cross-page links and the forecast chart. Colours follow the theme in
.streamlit/config.toml (design: docs/design).
"""

import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from sonarr_analyzer.dashboard import fmt_size  # noqa: F401 (re-exported for the pages)
from sonarr_analyzer.forecast import StorageTrend

# The project's logo, the same file as the website's (sonarr-analyzer-web/src/assets/logo.svg)
LOGO = Path(__file__).parent / "assets" / "logo.svg"

# Design tokens (light theme) for Plotly, which does not read the Streamlit theme
ACCENT = "#2b63c6"
POSITIVE = "#12784a"
NEGATIVE = "#c4352a"
WARNING = "#c98a1a"
MUTED = "#9ba2ac"
CODEC_COLORS = {"H.264": WARNING, "HEVC": ACCENT, "AV1": POSITIVE}
BAND = "rgba(43,99,198,0.12)"
# The same tokens in the dark theme (docs/design): Plotly and pandas Stylers need literal colours
DARK_TOKENS = {
    ACCENT: "#78a8f3",
    POSITIVE: "#58c792",
    NEGATIVE: "#f07a6d",
    WARNING: "#e3a94e",
    BAND: "rgba(120,168,243,0.12)",
}

# Pill colours (Streamlit theme colour names)
CHANGE_PILLS = {"New": "blue", "Grown": "orange", "Shrunk": "green", "Removed": "green"}
SCHEDULE_PILLS = {"Healthy": "green", "Failed": "red", "Paused": "gray", "Not run yet": "gray"}
KIND_PILLS = {"Old codec": "orange", "High bitrate": "gray"}
MODE_PILLS = {"Full": "blue", "Fast": "gray"}


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def literal(text: str) -> str:
    """Escape Markdown, so text people typed (usernames, device names) can't become links
    or images when shown with st.markdown."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~$])", r"\\\1", str(text))


def fmt_month(ts: Optional[pd.Timestamp]) -> str:
    return "—" if ts is None else pd.Timestamp(ts).strftime("%b %Y")


def fmt_datetime(value: Optional[str], with_year: bool = True) -> str:
    """'2026-10-18 03:00:00' -> '18 Oct 2026, 03:00'."""
    if not value:
        return "—"
    ts = pd.Timestamp(value)
    return ts.strftime("%d %b %Y, %H:%M" if with_year else "%d %b, %H:%M")


def fmt_relative(value: Optional[str], now: Optional[datetime] = None) -> str:
    """'Today 03:00', 'Tomorrow 03:00', 'Yesterday 03:00' or '20 Oct 03:00'."""
    if not value:
        return "—"
    ts = pd.Timestamp(value)
    today = pd.Timestamp(now or datetime.now()).normalize()
    day = (ts.normalize() - today).days
    names = {0: "Today", 1: "Tomorrow", -1: "Yesterday"}
    return f"{names.get(day, ts.strftime('%d %b'))} {ts:%H:%M}"


def fmt_months(days: Optional[float]) -> str:
    if days is None:
        return "—"
    months = days / (365.25 / 12)
    return f"~{months:.0f} mo" if months >= 1 else f"~{max(days, 0):.0f} days"


def fmt_hours(hours: int) -> str:
    return f"{hours} h" if hours < 24 else f"{hours // 24} d"


def fmt_every(hours: int) -> str:
    """How often a schedule runs, as a person would say it: 'daily', 'every 6 h'."""
    names = {24: "daily", 168: "weekly"}
    if hours in names:
        return names[hours]
    return f"every {hours // 24} d" if hours % 24 == 0 else f"every {hours} h"


def is_dark() -> bool:
    """Whether the browser shows the dark theme (unknown on the very first run: light)."""
    try:
        return st.context.theme.type == "dark"
    except Exception:  # outside a script run, e.g. in tests
        return False


def themed(color: str, dark: Optional[bool] = None) -> str:
    """A light-theme token, or its dark-theme twin when the dark theme is on."""
    dark = is_dark() if dark is None else dark
    return DARK_TOKENS.get(color, color) if dark else color


def mono(text: str) -> str:
    return f"`{text}`"


# ---------------------------------------------------------------------------
# Layout pieces
# ---------------------------------------------------------------------------


def page_header(title: str, caption: Optional[str] = None):
    """Title + caption on the left; returns a right-aligned container for actions."""
    left, right = st.columns([3, 2], vertical_alignment="bottom")
    with left:
        st.title(title)
        if caption:
            st.caption(caption)
    return right.container(horizontal=True, horizontal_alignment="right")


def metric_strip(metrics: Sequence[Dict]) -> None:
    """
    One bordered row of metrics. Each item: label, value and optionally delta,
    delta_color ("off", "normal", "inverse" or a theme colour), description, help.
    """
    with st.container(border=True):
        for col, m in zip(st.columns(len(metrics)), metrics):
            with col:
                delta = m.get("delta")
                textual = isinstance(delta, str) and delta[:1] not in ("+", "-")
                st.metric(
                    m["label"],
                    m["value"],
                    delta=delta,
                    delta_color=m.get("delta_color", "off"),
                    delta_arrow="off" if textual or m.get("no_arrow") else "auto",
                    delta_description=m.get("description"),
                    help=m.get("help"),
                )


def section_link(label: str, page: str, tab: Optional[str] = None, key: Optional[str] = None):
    """A tertiary button that opens another page (and optionally one of its tabs)."""
    st.button(
        label,
        type="tertiary",
        icon=":material/arrow_forward:",
        icon_position="right",
        key=key or f"link_{page}_{tab}_{label}",
        on_click=go_to,
        args=(page, tab),
    )


def section_header(
    title: str,
    link: Optional[str] = None,
    page: Optional[str] = None,
    tab: Optional[str] = None,
    key: Optional[str] = None,
) -> None:
    """Section heading with an optional link to another page, right after the title
    (a table's toolbar appears over its top-right corner on hover and would cover it)."""
    with st.container(horizontal=True, vertical_alignment="center"):
        st.header(title, anchor=False, width="content")
        if link and page:
            section_link(link, page, tab, key)


def go_to(page: str, tab: Optional[str] = None) -> None:
    """Switch page on the next run (handled in app.py); `tab` preselects a tab there."""
    st.session_state["nav_target"] = page
    if tab:
        st.session_state[f"{page}_tab"] = tab


def pill_column(label: str, colors: Dict[str, str], **kwargs):
    """A read-only table column showing each value as a coloured pill."""
    return st.column_config.MultiselectColumn(
        label, options=list(colors), color=list(colors.values()), disabled=True, **kwargs
    )


def as_pills(values: pd.Series) -> pd.Series:
    """Values for a pill_column: one-element lists (empty for missing values)."""
    return values.map(lambda v: [v] if isinstance(v, str) and v else [])


def table(df, column_config: Optional[Dict] = None, rows: int = 8, **kwargs) -> None:
    """Compact dataframe about `rows` rows tall, without the index."""
    n = len(getattr(df, "data", df))  # a pandas Styler wraps the frame in .data
    height = min(n, rows) * 32 + 38 if n else "auto"
    st.dataframe(
        df,
        hide_index=True,
        column_config=column_config,
        height=height,
        row_height=32,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------


def _layout(fig: go.Figure, height: int, legend: bool) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=0, r=0, t=8, b=0),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        xaxis_title=None,
        yaxis_title=None,
        hovermode="x unified",
    )
    return fig


def forecast_chart(
    trends: pd.DataFrame,
    trend: Optional[StorageTrend],
    capacity_gb: Optional[float] = None,
    horizon_days: int = 365,
    height: int = 240,
    legend: bool = True,
    today: bool = True,
) -> None:
    """Library size (TB): history, dashed trend, ±2σ band and the line where it fills the disks
    (the free space plus today's library: other data on those disks doesn't count)."""
    dates = pd.to_datetime(trends["analysis_date"])
    accent, negative, muted = themed(ACCENT), themed(NEGATIVE), MUTED
    fig = go.Figure()
    if trend is not None:
        end = trend.last_date + pd.Timedelta(days=horizon_days)
        if capacity_gb and trend.slope_gb_per_day > 0:
            full = trend.date_reaching(capacity_gb)
            if full is not None and full > trend.last_date:
                end = max(end, full + pd.Timedelta(days=30))
        future = pd.date_range(trend.last_date, end, periods=40)
        predicted = trend.predict(future) / 1024
        band = 2 * trend.residual_std_gb / 1024
        if band > 0:
            fig.add_trace(
                go.Scatter(
                    x=list(future) + list(future[::-1]),
                    y=list(predicted + band) + list((predicted - band)[::-1]),
                    fill="toself",
                    fillcolor=themed(BAND),
                    line=dict(width=0),
                    hoverinfo="skip",
                    name="Likely range",
                )
            )
        fig.add_trace(
            go.Scatter(
                x=future,
                y=predicted,
                mode="lines",
                name="Trend",
                line=dict(color=accent, width=2, dash="dash"),
                hovertemplate="%{y:.2f} TB",
            )
        )
    fig.add_trace(
        go.Scatter(
            x=dates,
            y=trends["total_storage_gb"] / 1024,
            mode="lines+markers",
            name="Library size",
            line=dict(color=accent, width=2.5),
            marker=dict(size=5),
            hovertemplate="%{y:.2f} TB",
        )
    )
    if capacity_gb:
        fig.add_hline(
            y=capacity_gb / 1024,
            line=dict(color=negative, width=1.5, dash="dash"),
            annotation_text=f"Full at {fmt_size(capacity_gb)}",
            annotation_position="top left",
            annotation_font_color=negative,
        )
    if today:
        fig.add_vline(x=datetime.now(), line=dict(color=muted, width=1, dash="dot"))
    # From zero, so growth isn't exaggerated by a truncated axis
    fig.update_yaxes(ticksuffix=" TB", rangemode="tozero")
    st.plotly_chart(_layout(fig, height, legend), config={"displayModeBar": False})


def share_bar(shares: pd.DataFrame, label_col: str, value_col: str, height: int = 100) -> None:
    """One horizontal 100% stacked bar (e.g. storage share by codec)."""
    total = shares[value_col].sum() or 1
    fig = go.Figure()
    for _, row in shares.iterrows():
        name = row[label_col]
        fig.add_trace(
            go.Bar(
                y=[""],
                x=[row[value_col] / total * 100],
                name=name,
                orientation="h",
                marker_color=themed(CODEC_COLORS.get(name, MUTED)),
                hovertemplate=f"{name}: %{{x:.0f}}%<extra></extra>",
            )
        )
    fig.update_layout(barmode="stack", xaxis=dict(range=[0, 100], ticksuffix="%"))
    _layout(fig, height, True)
    fig.update_layout(margin=dict(l=0, r=0, t=36, b=0), legend=dict(y=1.25, traceorder="normal"))
    st.plotly_chart(fig, config={"displayModeBar": False})


def codec_order(names: List[str]) -> List[str]:
    known = [c for c in ("H.264", "HEVC", "AV1") if c in names]
    return known + sorted(n for n in names if n not in known)


def schedule_status(schedule: Optional[Dict]) -> str:
    if not schedule:
        return ""
    if not schedule.get("enabled"):
        return "Paused"
    return {"ok": "Healthy", "error": "Failed"}.get(schedule.get("last_status"), "Not run yet")


def color_text(df: pd.DataFrame, colors: Dict[str, str], precision: Optional[Dict] = None):
    """
    A Styler that colours whole columns' text (e.g. savings green, z-scores red).
    Floats show 1 decimal (2 for "Z"); `precision` overrides per column.
    """
    digits = {c: 1 for c in df.select_dtypes("number").columns}
    if "Z" in digits:
        digits["Z"] = 2
    digits.update(precision or {})
    styler = df.style.format({c: f"{{:,.{d}f}}" for c, d in digits.items()}, na_rep="—")
    for column, color in colors.items():
        if column in df:
            styler = styler.map(lambda _v, c=themed(color): f"color: {c}", subset=[column])
    return styler


def signed_int(value: Optional[float]) -> Optional[str]:
    """'+3' / '-2'; None for no value or no change, so a strip shows no '0' pill."""
    if not value:
        return None
    return f"{int(value):+,d}"
