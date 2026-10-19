import re
from datetime import datetime
from typing import List

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from sonarr_analyzer.forecast import MIN_POINTS, fit_storage_trend
from sonarr_analyzer.storage import HistoryDatabase
from sonarr_analyzer.ui.components import storage_change_metric, storage_evolution_chart
from sonarr_analyzer.ui.resources import get_history_db
from sonarr_analyzer.ui.session import current_instance, current_user


def render() -> None:
    st.title("📈 Historical Analysis")
    user_id = current_user()["id"]
    inst = current_instance()
    db = get_history_db()
    available_dates = db.get_analysis_dates(user_id, inst)

    if not available_dates:
        st.info("📭 No historical data yet. Run an analysis first!")
        return

    st.success(f"📊 Found {len(available_dates)} historical analyses  ·  Instance: `{inst}`")

    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        ["📅 All Analyses", "🔄 Compare Dates", "📈 Trends", "📡 Codec & Quality", "🔮 Forecast"]
    )
    with tab1:
        _all_analyses_tab(db, user_id, inst)
    with tab2:
        _compare_tab(db, user_id, inst, available_dates)
    with tab3:
        _trends_tab(db, user_id, inst)
    with tab4:
        _codec_tab(db, user_id, inst)
    with tab5:
        _forecast_tab(db, user_id, inst)
        _manage_data(db, user_id, inst, available_dates)


def _all_analyses_tab(db: HistoryDatabase, user_id: int, inst: str) -> None:
    trends = db.get_global_trends(user_id, inst)
    if trends is None or len(trends) == 0:
        return
    disp = trends[
        [
            "analysis_date",
            "total_series",
            "total_episodes",
            "total_storage_gb",
            "mean_avg_size_mb",
            "outlier_count",
        ]
    ].copy()
    disp["total_storage_gb"] = disp["total_storage_gb"].round(2)
    disp["mean_avg_size_mb"] = disp["mean_avg_size_mb"].round(2)
    st.dataframe(disp)

    storage_evolution_chart(trends)

    fig2 = go.Figure()
    fig2.add_trace(
        go.Scatter(
            x=trends["analysis_date"],
            y=trends["mean_avg_size_mb"].round(2),
            mode="lines+markers",
            name="Mean Avg Size (MB)",
            line=dict(color="#2ecc71", width=3),
        )
    )
    fig2.update_layout(xaxis_title="Date", yaxis_title="Mean Average Size (MB)", height=400)
    st.plotly_chart(fig2)


def _compare_tab(db: HistoryDatabase, user_id: int, inst: str, available_dates: List[str]) -> None:
    col1, col2 = st.columns(2)
    with col1:
        date1 = st.selectbox(
            "First date (older)",
            options=available_dates,
            index=1 if len(available_dates) > 1 else 0,
            key="compare_date1",
        )
    with col2:
        date2 = st.selectbox(
            "Second date (newer)", options=available_dates, index=0, key="compare_date2"
        )

    if not st.button("🔄 Compare", type="primary"):
        return
    if date1 == date2:
        st.warning("Please select two different dates")
        return

    with st.spinner("Comparing..."):
        comparison_df = db.compare_dates(user_id, date1, date2, inst)
    if comparison_df is None or len(comparison_df) == 0:
        st.error("Failed to compare dates")
        return

    new_s = len(comparison_df[comparison_df["status"] == "new"])
    removed_s = len(comparison_df[comparison_df["status"] == "removed"])
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("New Series", new_s)
    with c2:
        st.metric("Removed Series", removed_s)
    with c3:
        storage_change_metric("Storage Change", comparison_df["size_change_gb"].sum())
    with c4:
        existing = comparison_df[comparison_df["status"] == "existing"]
        avg_change = existing["avg_size_change_mb"].mean() if len(existing) else 0.0
        st.metric(
            "Avg Size Change",
            f"{abs(avg_change):.2f} MB",
            delta=f"{avg_change:+.2f} MB",
            delta_color="inverse",
        )

    disp_comp = comparison_df.copy()
    for col in ["size_change_gb", "size_change_pct", "avg_size_change_mb"]:
        disp_comp[col] = disp_comp[col].round(2)
    for col in ["episode_count_old", "episode_count_new"]:
        disp_comp[col] = disp_comp[col].fillna(0).astype(int)
    st.dataframe(
        disp_comp[
            [
                "series_title",
                "status",
                "episodes_change",
                "size_change_gb",
                "size_change_pct",
                "avg_size_change_mb",
            ]
        ],
        height=400,
    )

    top_changes = comparison_df.nlargest(10, "size_change_gb")
    colors = ["#28a745" if x < 0 else "#dc3545" for x in top_changes["size_change_gb"]]
    fig = go.Figure(
        go.Bar(
            y=top_changes["series_title"],
            x=top_changes["size_change_gb"].round(2),
            orientation="h",
            marker=dict(color=colors),
            text=top_changes["size_change_gb"].round(2),
            textposition="outside",
        )
    )
    fig.update_layout(
        xaxis_title="Size Change (GB)", height=500, yaxis={"categoryorder": "total ascending"}
    )
    st.plotly_chart(fig)

    csv = comparison_df.to_csv(index=False).encode("utf-8")
    st.download_button(
        "📥 Download Comparison CSV",
        csv,
        f"comparison_{date1[:10]}_vs_{date2[:10]}.csv",
        "text/csv",
    )


def _trends_tab(db: HistoryDatabase, user_id: int, inst: str) -> None:
    series_list = db.list_series(user_id, inst)
    if len(series_list) == 0:
        st.info("No series data in history yet")
        return

    titles = dict(zip(series_list["series_id"], series_list["series_title"]))
    selected_series = st.selectbox(
        "Select series", options=list(titles), format_func=lambda x: titles[x]
    )
    if not st.button("📊 Show Trend"):
        return

    ts_size = db.get_time_series(user_id, selected_series, "total_size_gb", inst)
    ts_episodes = db.get_time_series(user_id, selected_series, "episode_count", inst)
    ts_avg = db.get_time_series(user_id, selected_series, "avg_size_mb", inst)
    if ts_size is None or len(ts_size) == 0:
        st.warning("No historical data for this series")
        return

    st.subheader(f"Trend for: {ts_size['series_title'].iloc[0]}")
    fig = make_subplots(
        rows=3,
        cols=1,
        subplot_titles=("Total Size (GB)", "Episode Count", "Average Size (MB)"),
        vertical_spacing=0.1,
    )
    fig.add_trace(
        go.Scatter(
            x=ts_size["analysis_date"],
            y=ts_size["total_size_gb"].round(2),
            mode="lines+markers",
            name="Total Size",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=ts_episodes["analysis_date"],
            y=ts_episodes["episode_count"],
            mode="lines+markers",
            name="Episodes",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=ts_avg["analysis_date"],
            y=ts_avg["avg_size_mb"].round(2),
            mode="lines+markers",
            name="Avg Size",
        ),
        row=3,
        col=1,
    )
    fig.update_layout(height=900, showlegend=False)
    st.plotly_chart(fig)


def _codec_tab(db: HistoryDatabase, user_id: int, inst: str) -> None:
    st.subheader("Storage by Codec / Quality Over Time")
    group_by = st.radio(
        "Group by", ["codec", "quality"], horizontal=True, format_func=str.title, key="codec_group"
    )
    label = group_by.title()
    codec_df = db.get_codec_trends(user_id, inst, group_by)
    if codec_df is None or len(codec_df) == 0:
        st.info("No data available yet. Run a full analysis to populate this view.")
        return
    if group_by == "codec" and (codec_df["group"] == "Unknown").all():
        st.info(
            "Codec information is only recorded by analyses from v0.5 on. "
            "Run a new full analysis to see it here."
        )

    latest_date = codec_df["analysis_date"].max()
    latest = codec_df[codec_df["analysis_date"] == latest_date]

    cc1, cc2 = st.columns(2)
    with cc1:
        fig_pie = px.pie(
            latest,
            names="group",
            values="total_size_gb",
            title=f"Storage by {group_by} ({latest_date[:10]})",
            color_discrete_sequence=px.colors.qualitative.Set3,
        )
        fig_pie.update_traces(textinfo="percent+label")
        st.plotly_chart(fig_pie)
    with cc2:
        fig_bar = px.bar(
            latest,
            x="group",
            y="series_count",
            title=f"Series count by {group_by}",
            color="group",
            color_discrete_sequence=px.colors.qualitative.Set3,
        )
        fig_bar.update_layout(showlegend=False, xaxis_title=label)
        st.plotly_chart(fig_bar)

    if codec_df["analysis_date"].nunique() > 1:
        st.subheader(f"{label} Evolution Over Time")
        fig_area = px.area(
            codec_df,
            x="analysis_date",
            y="total_size_gb",
            color="group",
            title=f"Storage (GB) by {group_by} over time",
            labels={"group": label},
            color_discrete_sequence=px.colors.qualitative.Set3,
        )
        st.plotly_chart(fig_area)


def _forecast_tab(db: HistoryDatabase, user_id: int, inst: str) -> None:
    st.subheader("🔮 Storage Forecast")
    trends = db.get_global_trends(user_id, inst)
    trend = (
        fit_storage_trend(trends["analysis_date"], trends["total_storage_gb"])
        if trends is not None
        else None
    )
    if trend is None:
        st.info(
            f"At least {MIN_POINTS} historical analyses spanning more than a day are needed "
            "to generate a forecast."
        )
        return

    horizon = st.select_slider(
        "Forecast horizon",
        options=[30, 90, 180, 365],
        value=90,
        format_func=lambda d: f"{d} days",
    )
    future = pd.date_range(
        trend.last_date, trend.last_date + pd.Timedelta(days=horizon), periods=24
    )
    predicted = trend.predict(future)
    band = 2 * trend.residual_std_gb

    fig = go.Figure()
    if band > 0:
        fig.add_trace(
            go.Scatter(
                x=list(future) + list(future[::-1]),
                y=list(predicted + band) + list((predicted - band)[::-1]),
                fill="toself",
                fillcolor="rgba(231,76,60,0.12)",
                line=dict(width=0),
                hoverinfo="skip",
                name="Likely range (±2σ)",
            )
        )
    fig.add_trace(
        go.Scatter(
            x=pd.to_datetime(trends["analysis_date"]),
            y=trends["total_storage_gb"].round(2),
            mode="lines+markers",
            name="Historical",
            line=dict(color="#3498db", width=3),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=future,
            y=predicted.round(2),
            mode="lines",
            name="Forecast",
            line=dict(color="#e74c3c", width=2, dash="dash"),
        )
    )
    fig.update_layout(xaxis_title="Date", yaxis_title="Total Storage (GB)", height=400)
    st.plotly_chart(fig)

    projected = float(predicted[-1])
    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Trend", f"{trend.gb_per_month:+.2f} GB/month")
    with c2:
        st.metric(f"Projected in {horizon} days", f"{projected:.2f} GB")
    with c3:
        storage_change_metric("Expected growth", projected - trend.last_value_gb)

    _capacity_estimate(trends, trend)


def _capacity_estimate(trends: pd.DataFrame, trend) -> None:
    st.markdown("#### 💽 Disk space")
    with_disk = (
        trends.dropna(subset=["disk_free_gb", "disk_total_gb"])
        if "disk_free_gb" in trends
        else trends.iloc[0:0]
    )
    if len(with_disk):
        latest = with_disk.sort_values("analysis_date").iloc[-1]
        free, total = float(latest["disk_free_gb"]), float(latest["disk_total_gb"])
        st.markdown(
            f"Disks holding the library: **{free / 1024:.2f} TB free** of {total / 1024:.2f} TB "
            f"(as of {str(latest['analysis_date'])[:10]})"
        )
        when = trend.date_free_space_runs_out(free)
        if when is None:
            st.success("Storage is not growing at the current trend.")
        else:
            days_left = (when - pd.Timestamp.now()).days
            st.info(
                f"At {trend.gb_per_month:+.1f} GB/month, the free space runs out around "
                f"**{when:%Y-%m-%d}** (in about {max(days_left, 0)} days). Assumes only the "
                "TV library grows on these disks."
            )
    else:
        st.caption(
            "Run a new analysis to record free disk space from Sonarr, or enter a capacity below."
        )

    with st.expander("Custom capacity"):
        capacity = st.number_input(
            "Library capacity (GB)", min_value=0.0, value=0.0, step=100.0, key="custom_capacity"
        )
        if capacity <= 0:
            return
        if trend.last_value_gb >= capacity:
            st.warning(
                f"Current storage ({trend.last_value_gb:.0f} GB) is already above "
                f"{capacity:.0f} GB."
            )
            return
        when = trend.date_reaching(capacity)
        if when is None:
            st.success("Storage is not growing at the current trend.")
        else:
            days_left = (when - pd.Timestamp.now()).days
            st.info(
                f"At the current trend you will reach **{capacity:.0f} GB** around "
                f"**{when:%Y-%m-%d}** (in about {max(days_left, 0)} days)."
            )


def _manage_data(db: HistoryDatabase, user_id: int, inst: str, available_dates: List[str]) -> None:
    st.markdown("---")
    st.subheader("⚙️ Manage Historical Data")
    mc1, mc2 = st.columns(2)
    with mc1:
        st.markdown("#### Delete Specific Analysis")
        date_to_delete = st.selectbox(
            "Select date to delete", options=available_dates, key="del_date"
        )
        if st.button("🗑️ Delete Analysis", type="secondary"):
            # Confirmation is tied to the selected date, so changing it asks again
            if st.session_state.get("confirm_delete") == date_to_delete:
                st.session_state.pop("confirm_delete", None)
                ok, msg = db.delete_analysis(user_id, date_to_delete, inst)
                if ok:
                    st.session_state.pop("sidebar_delta", None)
                    st.rerun()
                st.error(msg)
            else:
                st.session_state.confirm_delete = date_to_delete
                st.warning(f"Click again to confirm deleting the analysis from {date_to_delete}")
    with mc2:
        st.markdown("#### Cleanup Old Data")
        days_to_keep = st.number_input("Keep last N days", min_value=7, max_value=365, value=90)
        if st.button("🧹 Cleanup"):
            ok, msg = db.cleanup_old_data(user_id, days_to_keep, inst)
            if ok:
                st.success(msg)
                st.session_state.pop("sidebar_delta", None)
            else:
                st.error(msg)

    st.markdown("---")
    if st.button("📥 Export History to CSV"):
        data = db.history_csv(user_id, inst)
        if data is None:
            st.error("Could not export history")
        else:
            safe_inst = re.sub(r"[^A-Za-z0-9_-]", "_", inst)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            st.download_button(
                "Download CSV", data, f"sonarr_history_{safe_inst}_{ts}.csv", "text/csv"
            )
