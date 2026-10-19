from datetime import datetime
from typing import Dict, Optional

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from sonarr_analyzer.analysis import (
    DEFAULT_WORKERS,
    DEFAULT_Z_THRESHOLD,
    METRIC_LABELS,
    METRIC_PER_EPISODE,
    METRIC_PER_MINUTE,
    METRIC_UNITS,
    MODE_FAST,
    MODE_FULL,
    estimate_savings,
    run_analysis,
)
from sonarr_analyzer.media import EFFICIENT_CODECS, DiskUsage
from sonarr_analyzer.sonarr_client import DEFAULT_TIMEOUT, SonarrClient, SonarrError
from sonarr_analyzer.storage import DATE_FORMAT
from sonarr_analyzer.ui.resources import get_history_db
from sonarr_analyzer.ui.session import current_instance, current_user

MODE_LABELS = {
    MODE_FULL: "Full — every episode file: codec, runtime, MB/minute, per-episode detail",
    MODE_FAST: "Fast — series totals only (one request): storage and MB/episode",
}
METRIC_CHOICES = {
    "auto": "Auto (MB per minute when runtimes are available)",
    METRIC_PER_MINUTE: "MB per minute (fair to long episodes)",
    METRIC_PER_EPISODE: "MB per episode",
}


def render() -> None:
    st.title("📊 Current Analysis")
    user = current_user()
    inst = current_instance()

    sonarr_url = st.session_state.get("current_sonarr_url", "")
    api_key = st.session_state.get("current_api_key", "")

    if not sonarr_url or not api_key:
        st.warning("⚠️ Please configure your Sonarr connection first")
        st.info("Go to **🔑 Configuration** in the sidebar to set up your Sonarr credentials")
        return

    with st.expander("🔧 Current Configuration"):
        st.write(f"**User:** {user['username']}  |  **Instance:** `{inst}`")
        st.write(f"**Sonarr URL:** {sonarr_url}")
        st.write(f"**API Key:** {'*' * 20}{api_key[-4:]}")

    mode = st.radio(
        "Analysis mode", list(MODE_LABELS), format_func=MODE_LABELS.get, key="analysis_mode"
    )

    with st.expander("🔧 Advanced Options"):
        metric_choice = st.selectbox(
            "Outlier metric",
            list(METRIC_CHOICES),
            format_func=METRIC_CHOICES.get,
            disabled=mode == MODE_FAST,
            help="Fast mode has no runtimes, so it always uses MB per episode.",
        )
        z_threshold = st.number_input(
            "Z-Score Threshold",
            min_value=1.0,
            max_value=5.0,
            value=DEFAULT_Z_THRESHOLD,
            step=0.5,
        )
        absolute_threshold = st.number_input(
            "Absolute threshold, in the outlier metric's unit (0 = off)",
            min_value=0.0,
            max_value=10000.0,
            value=0.0,
        )
        workers = st.number_input(
            "Parallel requests to Sonarr", min_value=1, max_value=16, value=DEFAULT_WORKERS
        )
        timeout = st.number_input(
            "Request Timeout (s)", min_value=5, max_value=60, value=DEFAULT_TIMEOUT
        )
        save_to_history = st.checkbox("💾 Save to history", value=True)

    if st.button("🚀 Run Analysis", type="primary"):
        _run(
            user["id"],
            inst,
            sonarr_url,
            api_key,
            int(timeout),
            z_threshold,
            absolute_threshold or None,
            save_to_history,
            mode=mode,
            metric=None if metric_choice == "auto" or mode == MODE_FAST else metric_choice,
            workers=int(workers),
        )

    if st.session_state.get("analysis_df") is not None:
        display_analysis_results()


def _run(
    user_id: int,
    inst: str,
    sonarr_url: str,
    api_key: str,
    timeout: int,
    z_threshold: float,
    absolute_threshold: Optional[float],
    save_to_history: bool,
    mode: str = MODE_FULL,
    metric: Optional[str] = None,
    workers: int = DEFAULT_WORKERS,
) -> None:
    progress_bar = st.progress(0.0)
    status_text = st.empty()

    def on_progress(done: int, total: int, title: str) -> None:
        progress_bar.progress(done / total)
        status_text.text(f"Processing {done}/{total}: {title}")

    try:
        with SonarrClient(sonarr_url, api_key, timeout, pool_size=max(10, workers)) as client:
            if client.url_warning:
                st.warning(f"⚠️ {client.url_warning}")
            with st.spinner("🔄 Analysing library..."):
                result = run_analysis(
                    client,
                    z_threshold,
                    absolute_threshold,
                    max_workers=workers,
                    progress_cb=on_progress,
                    mode=mode,
                    metric=metric,
                )
    except SonarrError as e:
        st.error(str(e))
        return
    except Exception as e:
        st.error(f"❌ Unexpected error: {str(e)}")
        st.exception(e)
        return
    finally:
        progress_bar.empty()
        status_text.empty()

    if mode == MODE_FAST:
        st.success(f"✅ Found {result.total_series} series (fast mode: totals only)")
    else:
        st.success(
            f"✅ Found {result.total_series} series and {len(result.episodefile_df)} episode files"
        )
    if result.failed_series:
        failed = result.failed_series
        sample = ", ".join(failed[:5])
        extra = f" (+{len(failed) - 5} more)" if len(failed) > 5 else ""
        st.warning(f"⚠️ Could not fetch files for {len(failed)} series: {sample}{extra}")

    analysis_date = datetime.now().strftime(DATE_FORMAT)
    if save_to_history:
        ok, msg = get_history_db().save_result(user_id, result, analysis_date, inst)
        if ok:
            st.success(f"💾 {msg}")
        else:
            st.warning(f"⚠️ {msg}")

    st.session_state["analysis_df"] = result.analysis_df
    st.session_state["episodefile_df"] = result.episodefile_df if mode == MODE_FULL else None
    st.session_state["stats"] = result.stats
    st.session_state["analysis_date"] = analysis_date
    st.session_state["disk"] = result.disk
    st.session_state.pop("sidebar_delta", None)
    st.success("✅ Analysis complete!")


def display_analysis_results() -> None:
    analysis_df = st.session_state["analysis_df"]
    stats = st.session_state["stats"]
    episodefile_df: Optional[pd.DataFrame] = st.session_state.get("episodefile_df")
    disk: Optional[DiskUsage] = st.session_state.get("disk")
    metric = stats.get("metric", METRIC_PER_EPISODE)

    st.markdown("---")
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.metric("Total Series", len(analysis_df))
    with col2:
        st.metric("Total Episodes", f"{int(analysis_df['episode_count'].sum()):,}")
    with col3:
        st.metric("Total Storage", f"{analysis_df['total_size_gb'].sum():.2f} GB")
    with col4:
        st.metric("Avg Size/Episode", f"{analysis_df['avg_size_mb'].mean():.2f} MB")
    with col5:
        st.metric(
            "Outliers",
            stats.get("outlier_count", 0),
            f"{stats.get('outlier_percentage', 0):.2f}%",
            delta_color="inverse",
        )
    caption = (
        f"Outliers flagged by **{METRIC_LABELS[metric]}** "
        f"(library mean {stats.get('mean', 0):.1f} {METRIC_UNITS[metric]})"
    )
    if disk:
        caption += (
            f"  ·  Library disks: {disk.free_gb / 1024:.2f} TB free "
            f"of {disk.total_gb / 1024:.2f} TB"
        )
    st.caption(caption)

    tab1, tab2, tab3, tab4 = st.tabs(
        ["📋 Table", "📊 Charts", "🎬 Episode Breakdown", "🚨 Outliers & Savings"]
    )
    with tab1:
        _table_tab(analysis_df)
    with tab2:
        _charts_tab(analysis_df, metric)
    with tab3:
        _episodes_tab(analysis_df, episodefile_df)
    with tab4:
        _outliers_tab(analysis_df, stats)


def _has_detail(df: pd.DataFrame) -> bool:
    """False for fast-mode results, which carry no quality/codec/runtime."""
    for col in ("primary_codec", "primary_quality"):
        if col in df and (df[col] != "Unknown").any():
            return True
    return False


def _table_tab(analysis_df: pd.DataFrame) -> None:
    st.subheader("Series Analysis Table")
    detail = _has_detail(analysis_df)
    fcol1, fcol2, fcol3, fcol4 = st.columns([3, 2, 2, 1])
    with fcol1:
        search_term = st.text_input(
            "🔍 Search title",
            placeholder="Type to filter...",
            key="tbl_search",
            label_visibility="collapsed",
        )
    sel_qualities = sel_codecs = None
    if detail:
        with fcol2:
            qualities = sorted(analysis_df["primary_quality"].unique().tolist())
            sel_qualities = st.multiselect(
                "Quality", qualities, default=qualities, key="tbl_quality"
            )
        if "primary_codec" in analysis_df:
            with fcol3:
                codecs = sorted(analysis_df["primary_codec"].unique().tolist())
                sel_codecs = st.multiselect("Codec", codecs, default=codecs, key="tbl_codec")
    with fcol4:
        only_outliers = st.checkbox("Outliers only", value=False, key="tbl_outliers")

    filtered = analysis_df.copy()
    if search_term:
        filtered = filtered[filtered["title"].str.contains(search_term, case=False, na=False)]
    if sel_qualities is not None:
        filtered = filtered[filtered["primary_quality"].isin(sel_qualities)]
    if sel_codecs is not None:
        filtered = filtered[filtered["primary_codec"].isin(sel_codecs)]
    if only_outliers:
        filtered = filtered[filtered["is_outlier"]]

    columns = {
        "title": "Series Title",
        "primary_quality": "Quality",
        "primary_codec": "Codec",
        "episode_count": "Episodes",
        "total_size_gb": "Total Size (GB)",
        "avg_size_mb": "Avg Size (MB)",
        "mb_per_min": "MB/min",
        "z_score": "Z-Score",
        "is_outlier": "Outlier",
    }
    if not detail:
        for col in ("primary_quality", "primary_codec", "mb_per_min"):
            columns.pop(col)
    columns = {k: v for k, v in columns.items() if k in filtered}

    display_df = filtered[list(columns)].copy()
    for col in ("total_size_gb", "avg_size_mb", "mb_per_min", "z_score"):
        if col in display_df:
            display_df[col] = display_df[col].round(2)
    display_df = display_df.rename(columns=columns)
    st.caption(f"Showing {len(display_df)} of {len(analysis_df)} series")
    st.dataframe(display_df.sort_values("Z-Score", ascending=False), height=400)


def _breakdown(analysis_df: pd.DataFrame, column: str, label: str) -> None:
    stats = (
        analysis_df.groupby(column)
        .agg(series_count=("title", "count"), total_size_gb=("total_size_gb", "sum"))
        .reset_index()
        .sort_values("total_size_gb", ascending=False)
    )
    qc1, qc2 = st.columns(2)
    with qc1:
        fig_pie = px.pie(
            stats,
            names=column,
            values="total_size_gb",
            title=f"Storage by {label.lower()}",
            color_discrete_sequence=px.colors.qualitative.Set2,
        )
        fig_pie.update_traces(textinfo="percent+label")
        st.plotly_chart(fig_pie)
    with qc2:
        fig_bar = px.bar(
            stats,
            x=column,
            y="series_count",
            title=f"Series count by {label.lower()}",
            text="series_count",
            color=column,
            color_discrete_sequence=px.colors.qualitative.Set2,
        )
        fig_bar.update_traces(textposition="outside")
        fig_bar.update_layout(showlegend=False, xaxis_title="", yaxis_title="Series")
        st.plotly_chart(fig_bar)


def _charts_tab(analysis_df: pd.DataFrame, metric: str) -> None:
    unit = METRIC_UNITS[metric]
    st.subheader(f"Top 20 Series by {METRIC_LABELS[metric]}")
    top20 = analysis_df.nlargest(20, metric)
    colors = ["#e74c3c" if o else "#3498db" for o in top20["is_outlier"]]
    fig = go.Figure(
        go.Bar(
            y=top20["title"],
            x=top20[metric],
            orientation="h",
            marker=dict(color=colors),
            text=top20[metric].round(1),
            textposition="outside",
        )
    )
    fig.update_layout(
        xaxis_title=f"{METRIC_LABELS[metric]} ({unit})",
        height=600,
        yaxis={"categoryorder": "total ascending"},
    )
    st.plotly_chart(fig)

    if not _has_detail(analysis_df):
        st.info("Codec and quality breakdowns need a full analysis.")
        return
    if "primary_codec" in analysis_df:
        st.subheader("Codec Breakdown")
        _breakdown(analysis_df, "primary_codec", "Codec")
    st.subheader("Quality Breakdown")
    _breakdown(analysis_df, "primary_quality", "Quality")


def _episodes_tab(analysis_df: pd.DataFrame, episodefile_df: Optional[pd.DataFrame]) -> None:
    st.subheader("Episode-level Breakdown")
    if episodefile_df is None or len(episodefile_df) == 0:
        st.info(
            "Episode breakdown is only available for the current full analysis. "
            "Run a new full analysis to see this data."
        )
        return

    search_ep = st.text_input("Search series", key="ep_search")
    series_options = sorted(analysis_df["title"].tolist())
    if search_ep:
        series_options = [s for s in series_options if search_ep.lower() in s.lower()]
    if not series_options:
        st.info("No series match your search.")
        return

    selected_title = st.selectbox("Select a series", series_options, key="ep_series")
    selected_row = analysis_df[analysis_df["title"] == selected_title]
    if len(selected_row) == 0:
        return
    series_id = int(selected_row.iloc[0]["series_id"])
    eps = episodefile_df[episodefile_df["series_id"] == series_id].copy()
    if len(eps) == 0:
        st.info("No episode files found for this series.")
        return

    eps["size_mb"] = (eps["size_bytes"] / (1024**2)).round(2)
    if "runtime_minutes" in eps:
        eps["mb_per_min"] = (eps["size_mb"] / eps["runtime_minutes"]).round(1)
    eps = eps.sort_values("size_mb", ascending=False)

    avg_mb = eps["size_mb"].mean()
    ec1, ec2, ec3 = st.columns(3)
    with ec1:
        st.metric("Episodes", len(eps))
    with ec2:
        st.metric("Avg Size", f"{avg_mb:.2f} MB")
    with ec3:
        st.metric("Total Size", f"{eps['size_mb'].sum() / 1024:.2f} GB")

    fig_ep = go.Figure(
        go.Bar(
            x=eps["relative_path"].apply(lambda p: p.split("/")[-1] if p else "Unknown"),
            y=eps["size_mb"],
            marker_color=["#e74c3c" if s > avg_mb * 1.5 else "#3498db" for s in eps["size_mb"]],
        )
    )
    fig_ep.add_hline(
        y=avg_mb, line_dash="dash", line_color="orange", annotation_text=f"Avg: {avg_mb:.0f} MB"
    )
    fig_ep.update_layout(
        xaxis_title="Episode", yaxis_title="Size (MB)", height=400, xaxis_tickangle=-45
    )
    st.plotly_chart(fig_ep)

    columns = {
        "relative_path": "File",
        "season_number": "Season",
        "quality": "Quality",
        "video_codec": "Codec",
        "runtime_minutes": "Minutes",
        "size_mb": "Size (MB)",
        "mb_per_min": "MB/min",
    }
    columns = {k: v for k, v in columns.items() if k in eps}
    disp_eps = eps[list(columns)].rename(columns=columns)
    if "Minutes" in disp_eps:
        disp_eps["Minutes"] = disp_eps["Minutes"].round(0)
    st.dataframe(disp_eps, height=300)


def _outliers_tab(analysis_df: pd.DataFrame, stats: Dict) -> None:
    metric = stats.get("metric", METRIC_PER_EPISODE)
    unit = METRIC_UNITS[metric]
    df = analysis_df.join(estimate_savings(analysis_df))

    st.subheader("Outlier Series")
    outliers = df[df["is_outlier"]].sort_values("potential_savings_gb", ascending=False)
    if len(outliers) == 0:
        st.success("✅ No outliers detected!")
    else:
        st.warning(
            f"Found **{len(outliers)}** series with unusually large files  ·  "
            f"Potential saving if re-encoded: **{outliers['potential_savings_gb'].sum():.1f} GB**"
        )
        mean_value = stats.get("mean", 0) or 1
        for _, row in outliers.iterrows():
            _outlier_card(row, metric, unit, mean_value)

    _reencode_candidates(df)


def _outlier_card(row: pd.Series, metric: str, unit: str, mean_value: float) -> None:
    saving = row["potential_savings_gb"]
    header = f"{row['title']}  ·  {row[metric]:.1f} {unit}" + (
        f"  ·  💾 ~{saving:.1f} GB saving" if saving >= 0.1 else ""
    )
    codec = row.get("primary_codec", "Unknown")
    with st.expander(header):
        c1, c2 = st.columns(2)
        with c1:
            st.write(f"**Episodes:** {row['episode_count']}")
            st.write(f"**Total size:** {row['total_size_gb']:.2f} GB")
            st.write(f"**Quality:** {row.get('primary_quality', 'Unknown')}")
            st.write(f"**Codec:** {codec}")
        with c2:
            st.write(f"**Avg size:** {row['avg_size_mb']:.0f} MB/ep")
            if pd.notna(row.get("mb_per_min")):
                st.write(f"**Per minute:** {row['mb_per_min']:.1f} MB/min")
            st.write(f"**Z-Score:** {row['z_score']:.2f}")

        lines = [
            f"- Uses **{row[metric] / mean_value:.1f}×** the library average "
            f"({mean_value:.1f} {unit})"
        ]
        target = row.get("target_mb_per_min")
        if codec in EFFICIENT_CODECS:
            lines.append(
                f"- Already {codec}: the size comes from a high bitrate (e.g. a Bluray "
                "source), not an old codec. Shrinking it would mean lowering quality"
            )
        elif pd.notna(target) and target > 0:
            lines.append(
                f"- Re-encoded to HEVC, estimated at **{target:.1f} MB/min** "
                f"({row['target_basis']})"
            )
            if saving >= 0.1:
                lines.append(f"- That would free **~{saving:.1f} GB**")
        else:
            lines.append(f"- No re-encode estimate: {row['target_basis']}")
        st.markdown("\n".join(lines))


def _reencode_candidates(df: pd.DataFrame) -> None:
    st.markdown("---")
    st.subheader("🎯 Re-encode candidates")
    candidates = df[df["potential_savings_gb"] >= 1].sort_values(
        "potential_savings_gb", ascending=False
    )
    if len(candidates) == 0:
        reason = df["target_basis"].iloc[0] if len(df) else ""
        st.info(
            "No series in an older codec would free at least 1 GB by re-encoding to HEVC."
            + (f" ({reason})" if "full analysis" in reason else "")
        )
        return
    total = candidates["potential_savings_gb"].sum()
    st.markdown(
        f"Across the whole library (not only outliers), **{len(candidates)}** series in "
        f"H.264 or older codecs could free about **{total:.0f} GB** if re-encoded to HEVC."
    )
    st.caption(
        "Conservative estimate: each series is assumed to end up as large as the upper "
        "quartile of your own HEVC/AV1 series at the same resolution, and never below half "
        "its current size. Series already in HEVC/AV1 are not counted."
    )
    columns = {
        "title": "Series",
        "primary_codec": "Codec",
        "primary_quality": "Quality",
        "total_size_gb": "Size (GB)",
        "mb_per_min": "MB/min",
        "target_mb_per_min": "Reference MB/min",
        "potential_savings_gb": "Potential saving (GB)",
        "target_basis": "Reference",
    }
    columns = {k: v for k, v in columns.items() if k in candidates}
    table = candidates[list(columns)].rename(columns=columns)
    for col in ("Size (GB)", "MB/min", "Reference MB/min", "Potential saving (GB)"):
        if col in table:
            table[col] = table[col].round(1)
    st.dataframe(table.head(50), height=400)
    st.download_button(
        "📥 Download candidates CSV",
        table.to_csv(index=False).encode("utf-8"),
        "reencode_candidates.csv",
        "text/csv",
    )
