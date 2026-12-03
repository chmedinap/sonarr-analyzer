import pandas as pd
import streamlit as st

from sonarr_analyzer.config import demo_enabled
from sonarr_analyzer.overview import load_overview
from sonarr_analyzer.ui.components import (
    CHANGE_PILLS,
    KIND_PILLS,
    NEGATIVE,
    POSITIVE,
    SCHEDULE_PILLS,
    as_pills,
    color_text,
    fmt_datetime,
    fmt_every,
    fmt_relative,
    forecast_chart,
    go_to,
    metric_strip,
    page_header,
    pill_column,
    schedule_status,
    section_header,
    table,
)
from sonarr_analyzer.ui.library import (
    candidates_table,
    changes_table,
    forecast_line,
    latest_full_analysis,
    library_counts,
    library_metrics,
    outliers_table,
    staleness_warning,
)
from sonarr_analyzer.ui.resources import get_history_db
from sonarr_analyzer.ui.session import current_instance, current_user

SAVINGS_TAB = "Savings & outliers"
# Three tables share the row: keep everything but the series name narrow
COMPACT_COLUMNS = {
    "Series": st.column_config.TextColumn(width=125),
    "Codec": st.column_config.TextColumn(width=55),
    "Kind": st.column_config.Column(width=95),
    "Size (GB)": st.column_config.Column(width=68),
    "Saving (GB)": st.column_config.Column(width=86),
    "MB/min": st.column_config.Column(width=60),
    "MB/ep": st.column_config.Column(width=60),
    "Z": st.column_config.Column(width=45),
}


def _caption(inst: str, ov) -> str:
    latest = ov.latest
    parts = [f"Instance `{inst}`", library_counts(ov)]
    parts.append(f"Last analysis {fmt_datetime(latest['analysis_date'])}")
    parts.append(f"{latest.get('mode', 'full')} mode")
    sched = ov.schedule
    if sched and sched.get("enabled"):
        parts.append(f"scheduled {fmt_every(int(sched['frequency_hours']))}")
    elif sched:
        parts.append("schedule paused")
    else:
        parts.append("not scheduled")
    return " · ".join(parts)


def _short_date(value: str) -> str:
    return pd.Timestamp(value).strftime("%d %b")


def render() -> None:
    user_id = current_user()["id"]
    inst = current_instance()
    db = get_history_db()
    ov = load_overview(db, user_id, inst)

    if not ov.has_data:
        page_header("Dashboard", f"Instance `{inst}`")
        st.info("No analysis yet for this instance. Run one to see storage, savings and runway.")
        if not demo_enabled():
            st.button(
                "New analysis",
                type="primary",
                icon=":material/play_arrow:",
                on_click=go_to,
                args=("analysis",),
            )
        return

    actions = page_header("Dashboard", _caption(inst, ov))
    actions.button("History", icon=":material/history:", on_click=go_to, args=("history",))
    if not demo_enabled():
        actions.button(
            "New analysis",
            type="primary",
            icon=":material/play_arrow:",
            on_click=go_to,
            args=("analysis",),
        )

    warning = staleness_warning(ov)
    if warning:
        st.warning(warning, icon=":material/schedule:")

    metric_strip(library_metrics(ov))

    analysis_df = latest_full_analysis(db, user_id, inst, ov)
    metric = (ov.latest_full or {}).get("outlier_metric", "avg_size_mb")
    candidates = candidates_table(analysis_df)
    outliers = outliers_table(analysis_df, metric)
    comparison = (
        db.compare_dates(user_id, ov.previous["analysis_date"], ov.latest["analysis_date"], inst)
        if ov.previous
        else None
    )
    changes = changes_table(comparison)

    c1, c2, c3 = st.columns(3)
    with c1:
        section_header(
            "Top re-encode candidates",
            f"All {len(candidates)}" if len(candidates) else None,
            "analysis",
            SAVINGS_TAB,
            key="dash_cands",
        )
        if len(candidates):
            view = candidates[["Series", "Codec", "Size (GB)", "Saving (GB)"]].head(8)
            table(
                color_text(view, {"Saving (GB)": POSITIVE}, {"Size (GB)": 0, "Saving (GB)": 0}),
                COMPACT_COLUMNS,
            )
        else:
            st.caption("Run a full analysis to estimate re-encode savings.")
    with c2:
        unit = outliers.columns[2]
        section_header(
            f"Outliers by {unit}",
            f"All {len(outliers)}" if len(outliers) else None,
            "analysis",
            SAVINGS_TAB,
            key="dash_outl",
        )
        if len(outliers):
            # Kind says whether there is something to do (old codec) or not (high bitrate)
            view = outliers[["Series", "Kind", unit, "Z"]].head(8)
            view = view.assign(Kind=as_pills(view["Kind"]))
            table(
                color_text(view, {"Z": NEGATIVE}),
                {**COMPACT_COLUMNS, "Kind": pill_column("Kind", KIND_PILLS, width=95)},
            )
        else:
            st.caption("No outliers in the latest full analysis.")
    with c3:
        if ov.previous:
            st.header(
                f"Changes {_short_date(ov.previous['analysis_date'])} → "
                f"{_short_date(ov.latest['analysis_date'])}",
                anchor=False,
            )
        else:
            st.header("Changes", anchor=False)
        if len(changes):
            view = changes[["Series", "Status", "Δ Size"]].head(8)
            view = view.assign(Status=as_pills(view["Status"]))
            table(view, {"Status": pill_column("Status", CHANGE_PILLS)})
        else:
            st.caption(
                "No changes since the previous analysis."
                if ov.previous
                else "Changes appear after the second analysis."
            )

    # The demo has no Scheduler page: the forecast takes the whole row
    f_col, s_col = (st.container(), None) if demo_enabled() else st.columns([3, 2])
    with f_col, st.container(border=True):
        st.header("Storage forecast", anchor=False)
        if ov.trend is None:
            st.caption("Needs at least 3 analyses spanning more than a day.")
        else:
            st.markdown(forecast_line(ov))
            capacity = ov.trend.last_value_gb + ov.free_gb if ov.free_gb is not None else None
            forecast_chart(ov.trends, ov.trend, capacity, height=130, legend=False)
    if s_col is None:
        return
    with s_col, st.container(border=True):
        section_header("Schedules", "Manage", "scheduler", key="dash_sched")
        schedules = db.list_schedules(user_id)
        if not schedules:
            st.caption("No scheduled analyses.")
        else:
            rows = pd.DataFrame(
                {
                    "Instance": [s["instance_name"] for s in schedules],
                    "Runs": [fmt_every(int(s["frequency_hours"])) for s in schedules],
                    "Next": [
                        fmt_relative(s.get("next_run")) if s.get("enabled") else "—"
                        for s in schedules
                    ],
                    "Status": as_pills(pd.Series([schedule_status(s) for s in schedules])),
                }
            )
            table(rows, {"Status": pill_column("Status", SCHEDULE_PILLS)}, rows=5)
