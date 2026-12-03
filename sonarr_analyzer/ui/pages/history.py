import re
from datetime import datetime
from typing import List

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from sonarr_analyzer.config import demo_enabled
from sonarr_analyzer.overview import Overview, load_overview
from sonarr_analyzer.storage import HistoryDatabase
from sonarr_analyzer.ui.components import (
    CHANGE_PILLS,
    CODEC_COLORS,
    MODE_PILLS,
    MUTED,
    NEGATIVE,
    as_pills,
    codec_order,
    fmt_datetime,
    fmt_month,
    fmt_size,
    forecast_chart,
    metric_strip,
    page_header,
    pill_column,
    table,
)
from sonarr_analyzer.ui.library import changes_table
from sonarr_analyzer.ui.resources import get_history_db
from sonarr_analyzer.ui.session import current_instance, current_user

TABS = ["Forecast", "All analyses", "Compare", "Series trends", "Codec & quality"]


def render() -> None:
    user_id = current_user()["id"]
    inst = current_instance()
    db = get_history_db()
    ov = load_overview(db, user_id, inst)

    if not ov.has_data:
        page_header("History", f"No saved analyses for `{inst}` yet")
        st.info("Run an analysis with “Save to history” on to start tracking growth.")
        return

    first = pd.Timestamp(ov.dates[-1]).strftime("%d %b %Y")
    last = pd.Timestamp(ov.dates[0]).strftime("%d %b %Y")
    page_header("History", f"{len(ov.dates)} saved analyses for `{inst}` · {first} – {last}")

    tabs = st.tabs(TABS, key="history_tab", default=TABS[0], on_change="rerun")
    with tabs[0]:
        _forecast_tab(ov)
    with tabs[1]:
        _analyses_tab(db, user_id, inst, ov)
    with tabs[2]:
        _compare_tab(db, user_id, inst, ov.dates)
    with tabs[3]:
        _trends_tab(db, user_id, inst)
    with tabs[4]:
        _codec_tab(db, user_id, inst)


# ---------------------------------------------------------------------------
# Forecast
# ---------------------------------------------------------------------------


def _forecast_tab(ov: Overview) -> None:
    trend = ov.trend
    if trend is None:
        st.info("A forecast needs at least 3 saved analyses spanning more than a day.")
        return

    custom_tb = st.session_state.get("custom_capacity_tb", 0.0) or 0.0
    if custom_tb > 0:
        capacity = custom_tb * 1024
        free = capacity - trend.last_value_gb
        capacity_label = "custom capacity"
    elif ov.free_gb is not None:
        capacity = trend.last_value_gb + ov.free_gb
        free = ov.free_gb
        capacity_label = "library disks"
    else:
        capacity = free = None
        capacity_label = None

    runway = trend.runway(free) if free is not None and free > 0 else None
    recoverable = ov.recoverable_gb
    with_reencode = trend.runway(free + recoverable) if runway is not None and recoverable else None

    if free is not None and free <= 0:
        full_metric = {
            "label": "Disk full",
            "value": "Now",
            "delta": "capacity reached",
            "delta_color": "red",
        }
    elif runway is not None:
        earliest, latest = fmt_month(runway.earliest), fmt_month(runway.latest)
        full_metric = {
            "label": "Disk full",
            "value": f"≈ {fmt_month(runway.date)}",
            "delta": f"likely {earliest} – {latest}" if earliest != latest else "close fit",
            "delta_color": "red",
        }
    elif free is not None:
        full_metric = {"label": "Disk full", "value": "Not growing"}
    else:
        full_metric = {
            "label": "Disk full",
            "value": "—",
            "help": "Needs disk data from Sonarr or a custom capacity",
        }

    r2 = f" · R² {trend.r_squared:.2f}" if not pd.isna(trend.r_squared) else ""
    metric_strip(
        [
            full_metric,
            {
                "label": "Growth",
                "value": f"{trend.gb_per_month:+.0f} GB/mo",
                "delta": f"linear trend{r2}",
            },
            {
                "label": "Free now",
                "value": fmt_size(free) if free is not None else "—",
                "delta": f"of {fmt_size(capacity)} {capacity_label}" if capacity else None,
            },
            {
                "label": "With re-encoding",
                "value": f"≈ {fmt_month(with_reencode.date)}" if with_reencode else "—",
                "delta": f"if {fmt_size(recoverable)} is recovered" if with_reencode else None,
                "delta_color": "green",
                "help": "Disk full date if the re-encode candidates of the latest full "
                "analysis were converted to HEVC",
            },
        ]
    )

    with st.container(border=True):
        head, cap = st.columns([3, 1], vertical_alignment="bottom")
        head.header("Library size and forecast", anchor=False)
        cap.number_input(
            "Custom capacity (TB)",
            min_value=0.0,
            step=0.5,
            key="custom_capacity_tb",
            help="Override the capacity from Sonarr's disk data (0 = use library disks)",
        )
        forecast_chart(ov.trends, trend, capacity, height=240)


# ---------------------------------------------------------------------------
# All analyses
# ---------------------------------------------------------------------------


def _source(row) -> str:
    if row.get("source") == "scheduled":
        return "Scheduled"
    by = row.get("triggered_by")
    return f"Manual · {by}" if isinstance(by, str) and by else "Manual"


def _analyses_tab(db: HistoryDatabase, user_id: int, inst: str, ov: Overview) -> None:
    t = ov.trends.sort_values("analysis_date")
    delta = t["total_storage_gb"].diff()
    mode = t.get("mode", pd.Series("full", index=t.index)).fillna("full")
    rows = pd.DataFrame(
        {
            "Date": t["analysis_date"].map(fmt_datetime),
            "Mode": as_pills(mode.str.title()),
            "Series": t["total_series"],
            "Episodes": t["total_episodes"],
            "Storage": t["total_storage_gb"].map(fmt_size),
            "Δ Storage": delta.map(lambda v: fmt_size(v, signed=True) if pd.notna(v) else "—"),
            "Outliers": [
                "—" if m == "fast" else str(int(o)) for m, o in zip(mode, t["outlier_count"])
            ],
            "Source": [_source(r) for r in t.to_dict("records")],
        }
    ).iloc[::-1]

    def growth_red(value: str) -> str:
        return f"color: {NEGATIVE}" if isinstance(value, str) and value.startswith("+") else ""

    styled = rows.style.map(growth_red, subset=["Δ Storage"])
    st.dataframe(
        styled,
        hide_index=True,
        height=min(len(rows), 14) * 32 + 38,
        row_height=32,
        column_config={"Mode": pill_column("Mode", MODE_PILLS)},
    )

    if not demo_enabled():
        with st.expander("Manage history", icon=":material/settings:"):
            _manage(db, user_id, inst, ov.dates)


def _manage(db: HistoryDatabase, user_id: int, inst: str, dates: List[str]) -> None:
    c1, c2, c3 = st.columns(3)
    with c1:
        date = st.selectbox("Delete one analysis", dates, format_func=fmt_datetime, key="del_date")
        if st.button("Delete analysis", icon=":material/delete:", key="del_analysis"):
            # Confirmation is tied to the selected date, so changing it asks again
            if st.session_state.get("confirm_delete") == date:
                st.session_state.pop("confirm_delete", None)
                ok, msg = db.delete_analysis(user_id, date, inst)
                if ok:
                    st.session_state.pop("sidebar_delta", None)
                    st.rerun()
                st.error(msg)
            else:
                st.session_state.confirm_delete = date
                st.warning(f"Click again to delete the analysis from {fmt_datetime(date)}")
    with c2:
        days = st.number_input("Keep the last N days", 7, 365, 90, key="keep_days")
        if st.button("Clean up older analyses", icon=":material/cleaning_services:"):
            ok, msg = db.cleanup_old_data(user_id, days, inst)
            (st.success if ok else st.error)(msg)
    with c3:
        st.caption("Every series of every analysis, as CSV")
        if st.button("Prepare CSV export", icon=":material/download:"):
            data = db.history_csv(user_id, inst)
            if data is None:
                st.error("Could not export history")
            else:
                safe = re.sub(r"[^A-Za-z0-9_-]", "_", inst)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                st.download_button(
                    "Download CSV", data, f"sonarr_history_{safe}_{stamp}.csv", "text/csv"
                )


# ---------------------------------------------------------------------------
# Compare
# ---------------------------------------------------------------------------


def _compare_tab(db: HistoryDatabase, user_id: int, inst: str, dates: List[str]) -> None:
    if len(dates) < 2:
        st.info("Comparing needs at least two saved analyses.")
        return
    c1, arrow, c2 = st.columns([5, 1, 5], vertical_alignment="bottom")
    older = c1.selectbox("From", dates, index=1, format_func=fmt_datetime, key="compare_from")
    arrow.markdown(":material/arrow_forward:", text_alignment="center")
    newer = c2.selectbox("To", dates, index=0, format_func=fmt_datetime, key="compare_to")
    if older == newer:
        st.warning("Pick two different analyses.")
        return
    if older > newer:
        older, newer = newer, older

    comparison = db.compare_dates(user_id, older, newer, inst)
    if comparison is None or len(comparison) == 0:
        st.error("Could not compare these analyses.")
        return

    net = float(comparison["size_change_gb"].sum())
    episodes = int(comparison["episodes_change"].sum())
    metric_strip(
        [
            {"label": "New series", "value": int((comparison["status"] == "new").sum())},
            {"label": "Removed", "value": int((comparison["status"] == "removed").sum())},
            {
                "label": "Net storage",
                "value": fmt_size(net, signed=True),
                "delta": fmt_size(net, signed=True),
                "delta_color": "inverse",
            },
            {"label": "Episodes", "value": f"{episodes:+,d}"},
        ]
    )
    changes = changes_table(comparison)
    if len(changes):
        table(
            changes.assign(Status=as_pills(changes["Status"])),
            {"Status": pill_column("Status", CHANGE_PILLS)},
            rows=14,
        )
    else:
        st.caption("No changes between these analyses.")
    st.download_button(
        "Download comparison CSV",
        comparison.to_csv(index=False).encode("utf-8"),
        f"comparison_{older[:10]}_vs_{newer[:10]}.csv",
        "text/csv",
        icon=":material/download:",
    )


# ---------------------------------------------------------------------------
# Series trends
# ---------------------------------------------------------------------------


def _most_grown(db: HistoryDatabase, user_id: int, inst: str, ids: List[int]) -> int:
    """The series in both the first and the latest analysis whose size grew most (a flat
    one makes a dull first chart; a new one has no history), else the first one."""
    dates = db.get_analysis_dates(user_id, inst)
    cmp = db.compare_dates(user_id, dates[-1], dates[0], inst) if len(dates) > 1 else None
    if cmp is not None:
        cmp = cmp[cmp["status"] == "existing"]
    if cmp is None or not len(cmp):
        return ids[0]
    best = int(cmp.loc[cmp["size_change_gb"].idxmax(), "series_id"])
    return best if best in ids else ids[0]


def _trends_tab(db: HistoryDatabase, user_id: int, inst: str) -> None:
    series = db.list_series(user_id, inst)
    if len(series) == 0:
        st.info("No series in history yet.")
        return
    titles = dict(zip(series["series_id"], series["series_title"]))
    ids = list(titles)
    selected = st.selectbox(
        "Series",
        ids,
        index=ids.index(_most_grown(db, user_id, inst, ids)),
        format_func=titles.get,
        key="trend_series",
    )

    charts = [
        ("Total size", "total_size_gb", lambda v: fmt_size(v)),
        ("Episodes", "episode_count", lambda v: f"{int(v):,}"),
        ("Avg MB/episode", "avg_size_mb", lambda v: f"{v:,.0f} MB"),
    ]
    for col, (label, metric, fmt) in zip(st.columns(3), charts):
        ts = db.get_time_series(user_id, selected, metric, inst)
        with col:
            if ts is None or len(ts) == 0:
                st.metric(label, "—", border=True)
                continue
            values = ts[metric].tolist()
            change = values[-1] - values[0] if len(values) > 1 else None
            st.metric(
                label,
                fmt(values[-1]),
                delta=None if change is None else f"{change:+,.1f} since first",
                delta_color="off",
                chart_data=values,
                chart_type="line",
                border=True,
                height=220,
            )


# ---------------------------------------------------------------------------
# Codec & quality
# ---------------------------------------------------------------------------


def _codec_tab(db: HistoryDatabase, user_id: int, inst: str) -> None:
    group_by = st.segmented_control(
        "Group by", ["Codec", "Quality"], default="Codec", required=True, key="codec_group"
    )
    data = db.get_codec_trends(user_id, inst, (group_by or "Codec").lower())
    if data is None or len(data) == 0:
        st.info("No data yet. Run a full analysis.")
        return

    totals = data.groupby("analysis_date")["total_size_gb"].sum()
    data = data.assign(share=data["total_size_gb"] / data["analysis_date"].map(totals) * 100)
    groups = (
        codec_order(list(data["group"].unique()))
        if group_by == "Codec"
        else sorted(data["group"].unique())
    )
    dates = sorted(totals.index, reverse=True)
    labels = [pd.Timestamp(d).strftime("%d %b %Y") for d in dates]

    fig = go.Figure()
    for group in groups:
        part = data[data["group"] == group].set_index("analysis_date").reindex(dates)
        color = CODEC_COLORS.get(group) if group_by == "Codec" else None
        fig.add_trace(
            go.Bar(
                y=labels,
                x=part["share"].fillna(0),
                name=group,
                orientation="h",
                marker_color=color or (MUTED if group == "Unknown" else None),
                hovertemplate=f"{group}: %{{x:.0f}}%<extra></extra>",
            )
        )
    for label, date in zip(labels, dates):
        fig.add_annotation(
            x=1.01,
            xref="paper",
            y=label,
            text=f"{totals[date] / 1024:.2f} TB",
            showarrow=False,
            xanchor="left",
        )
    fig.update_layout(
        barmode="stack",
        height=max(170, 34 * len(dates) + 100),
        margin=dict(l=0, r=70, t=40, b=0),
        legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, traceorder="normal"),
        xaxis=dict(range=[0, 100], ticksuffix="%"),
        yaxis=dict(autorange="reversed"),
    )
    with st.container(border=True):
        st.header(f"Storage share by {(group_by or 'Codec').lower()}", anchor=False)
        st.plotly_chart(fig, config={"displayModeBar": False})
    st.caption("Codec data comes from full analyses only (v0.5+). Fast runs are skipped.")
