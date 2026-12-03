from datetime import datetime
from typing import Dict, Optional

import pandas as pd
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
    AnalysisResult,
    run_analysis,
)
from sonarr_analyzer.config import demo_enabled
from sonarr_analyzer.media import DiskUsage
from sonarr_analyzer.overview import load_overview
from sonarr_analyzer.sonarr_client import DEFAULT_TIMEOUT, SonarrClient, SonarrError
from sonarr_analyzer.storage import DATE_FORMAT
from sonarr_analyzer.ui.components import (
    ACCENT,
    KIND_PILLS,
    NEGATIVE,
    as_pills,
    codec_order,
    color_text,
    fmt_datetime,
    fmt_month,
    fmt_months,
    fmt_size,
    go_to,
    metric_strip,
    page_header,
    pill_column,
    share_bar,
    table,
)
from sonarr_analyzer.ui.library import candidates_table, library_metrics, outliers_table
from sonarr_analyzer.ui.resources import get_history_db
from sonarr_analyzer.ui.session import current_instance, current_user

TABS = ["Savings & outliers", "Series", "Charts", "Episodes"]
MODES = {"Full": MODE_FULL, "Fast": MODE_FAST}
MODE_DESCRIPTIONS = {
    MODE_FULL: "Every episode file: codec, runtime, MB/min, re-encode estimates and per-episode "
    "detail. ~13 s for 500 series.",
    MODE_FAST: "Series totals only, one request (~1 s). Tracks growth; no codec, outliers use "
    "MB/episode.",
}
METRIC_CHOICES = {
    "auto": "Auto (MB per minute when runtimes are available)",
    METRIC_PER_MINUTE: "MB per minute (fair to long episodes)",
    METRIC_PER_EPISODE: "MB per episode",
}


# ---------------------------------------------------------------------------
# Run panel
# ---------------------------------------------------------------------------


def _options_summary(mode: str) -> str:
    metric = st.session_state.get("opt_metric", "auto")
    if mode == MODE_FAST:
        metric_text = "MB/episode (fast mode)"
    elif metric == "auto":
        metric_text = "auto (MB/min)"
    else:
        metric_text = METRIC_UNITS[metric]
    parts = [
        f"outlier metric: {metric_text}",
        f"z ≥ {st.session_state.get('opt_z', DEFAULT_Z_THRESHOLD):.1f}",
    ]
    absolute = st.session_state.get("opt_abs", 0.0)
    if absolute:
        parts.append(f"absolute ≥ {absolute:g}")
    parts.append(f"{st.session_state.get('opt_workers', DEFAULT_WORKERS)} parallel requests")
    parts.append(f"timeout {st.session_state.get('opt_timeout', DEFAULT_TIMEOUT)} s")
    return " · ".join(parts)


def _options_popover(mode: str) -> None:
    with st.popover("Options", icon=":material/tune:"):
        st.selectbox(
            "Outlier metric",
            list(METRIC_CHOICES),
            format_func=METRIC_CHOICES.get,
            key="opt_metric",
            disabled=mode == MODE_FAST,
            help="Fast mode has no runtimes, so it always uses MB per episode.",
        )
        st.number_input("Z-score threshold", 1.0, 5.0, DEFAULT_Z_THRESHOLD, 0.5, key="opt_z")
        st.number_input(
            "Absolute threshold, in the metric's unit (0 = off)",
            0.0,
            10000.0,
            0.0,
            key="opt_abs",
        )
        st.number_input("Parallel requests", 1, 16, DEFAULT_WORKERS, key="opt_workers")
        st.number_input("Request timeout (s)", 5, 60, DEFAULT_TIMEOUT, key="opt_timeout")


def _run_panel(user: Dict, inst: str, url: str, api_key: str) -> None:
    with st.container(border=True):
        cols = st.columns([1.1, 3.0, 1.5, 1.4, 1.4], vertical_alignment="center")
        with cols[0]:
            label = st.segmented_control(
                "Mode", list(MODES), default="Full", required=True, key="analysis_mode"
            )
        mode = MODES[label or "Full"]
        cols[1].caption(MODE_DESCRIPTIONS[mode])
        with cols[2]:
            save = st.toggle("Save to history", value=True, key="opt_save")
        with cols[3]:
            with st.container(horizontal=True, horizontal_alignment="right"):
                _options_popover(mode)
        with cols[4]:
            run = st.button(
                "Run analysis", type="primary", icon=":material/play_arrow:", width="stretch"
            )
        st.caption(f"`{_options_summary(mode)}`")

    if run:
        _run(user, inst, url, api_key, mode, save)


def _run(user: Dict, inst: str, url: str, api_key: str, mode: str, save: bool) -> None:
    metric_choice = st.session_state.get("opt_metric", "auto")
    workers = int(st.session_state.get("opt_workers", DEFAULT_WORKERS))
    slot = st.empty()
    messages = []
    try:
        with slot.status("Analysing library…", expanded=True):
            progress = st.progress(0.0, text="Fetching series…")

            def on_progress(done: int, total: int, title: str) -> None:
                progress.progress(done / total, text=f"{done}/{total} · {title}")

            timeout = int(st.session_state.get("opt_timeout", DEFAULT_TIMEOUT))
            with SonarrClient(url, api_key, timeout, pool_size=max(10, workers)) as client:
                if client.url_warning:
                    messages.append(("warning", client.url_warning))
                result = run_analysis(
                    client,
                    st.session_state.get("opt_z", DEFAULT_Z_THRESHOLD),
                    st.session_state.get("opt_abs", 0.0) or None,
                    max_workers=workers,
                    progress_cb=on_progress,
                    mode=mode,
                    metric=None if metric_choice == "auto" or mode == MODE_FAST else metric_choice,
                )
    except SonarrError as e:
        slot.error(str(e), icon=":material/error:")
        return
    except Exception as e:
        slot.error(f"Unexpected error: {e}", icon=":material/error:")
        st.exception(e)
        return

    analysis_date = datetime.now().strftime(DATE_FORMAT)
    saved_text = "not saved"
    if save:
        ok, msg = get_history_db().save_result(
            user["id"], result, analysis_date, inst, source="manual", triggered_by=user["username"]
        )
        saved_text = "saved to history" if ok else "not saved"
        if not ok:
            messages.append(("warning", msg))

    files = f", {len(result.episodefile_df):,} files" if mode == MODE_FULL else " (fast mode)"
    slot.success(
        f"Complete · {result.total_series:,} series{files} in {result.duration_s or 0:.0f} s · "
        f"{saved_text}",
        icon=":material/check_circle:",
    )
    if result.failed_series:
        failed = result.failed_series
        extra = f" (+{len(failed) - 5} more)" if len(failed) > 5 else ""
        messages.append(
            (
                "warning",
                f"Could not fetch files for {len(failed)} series: {', '.join(failed[:5])}{extra}",
            )
        )
    for kind, text in messages:
        getattr(st, kind)(text)

    st.session_state["analysis_result"] = result
    st.session_state["analysis_date"] = analysis_date
    st.session_state["analysis_z"] = st.session_state.get("opt_z", DEFAULT_Z_THRESHOLD)
    st.session_state.pop("sidebar_delta", None)


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


def _saved_result(user_id: int, inst: str, ov) -> Optional[AnalysisResult]:
    """The newest saved analysis (preferring a full one) as an AnalysisResult."""
    summary = ov.latest_full or ov.latest
    if not summary:
        return None
    df = get_history_db().load_analysis(user_id, summary["analysis_date"], inst)
    if df is None:
        return None
    df = df.rename(columns={"series_title": "title"})
    metric = summary.get("outlier_metric") or METRIC_PER_EPISODE
    if metric not in df or df[metric].isna().all():
        metric = METRIC_PER_EPISODE
    disk = None
    if summary.get("disk_total_gb") is not None and not pd.isna(summary.get("disk_total_gb")):
        disk = DiskUsage(
            int(summary["disk_total_gb"] * 1024**3), int(summary["disk_free_gb"] * 1024**3), []
        )
    return AnalysisResult(
        analysis_df=df,
        episodefile_df=pd.DataFrame(),
        stats={
            "metric": metric,
            "mean": float(df[metric].mean()),
            "outlier_count": int(summary.get("outlier_count") or 0),
        },
        total_series=len(df),
        mode=summary.get("mode", MODE_FULL),
        disk=disk,
    )


def render() -> None:
    user = current_user()
    inst = current_instance()
    url = st.session_state.get("current_sonarr_url", "")
    api_key = st.session_state.get("current_api_key", "")

    demo = demo_enabled()  # read-only: the saved analysis, no scan and no connection details
    scan = url and api_key and not demo
    page_header("Analysis", f"Scan `{inst}` · {url} · API key ••••{api_key[-4:]}" if scan else None)

    if not demo and (not url or not api_key):
        st.warning("No Sonarr instance is active.")
        st.button(
            "Add an instance",
            icon=":material/dns:",
            on_click=go_to,
            args=("instances",),
        )
        return

    if not demo:
        _run_panel(user, inst, url, api_key)

    ov = load_overview(get_history_db(), user["id"], inst)
    result: Optional[AnalysisResult] = st.session_state.get("analysis_result")
    if result is None:
        result = _saved_result(user["id"], inst, ov)
        if result is None:
            st.info("Run an analysis to see savings, outliers and per-series detail.")
            return
        date = (ov.latest_full or ov.latest)["analysis_date"]
        st.caption(f"Showing the saved analysis from {fmt_datetime(date)}.")

    if ov.has_data:
        metric_strip(library_metrics(ov))

    tabs = st.tabs(TABS, key="analysis_tab", default=TABS[0], on_change="rerun")
    with tabs[0]:
        _savings_tab(result, ov)
    with tabs[1]:
        _series_tab(result)
    with tabs[2]:
        _charts_tab(result)
    with tabs[3]:
        _episodes_tab(result)


def _savings_tab(result: AnalysisResult, ov) -> None:
    df = result.analysis_df
    metric = result.stats.get("metric", METRIC_PER_EPISODE)
    if "potential_savings_gb" not in df or df["potential_savings_gb"].isna().all():
        st.info("Re-encode estimates need a full analysis (codec and runtime data).")
        savings = pd.Series(0.0, index=df.index)
    else:
        savings = df["potential_savings_gb"].fillna(0)

    candidates = candidates_table(df)
    total = float(candidates["Saving (GB)"].sum()) if len(candidates) else 0.0
    outliers = df[df["is_outlier"]]
    outlier_saving = float(savings[outliers.index].sum())
    old_codec_outliers = int((savings[outliers.index] >= 0.1).sum())

    b1, b2, b3 = st.columns(3)
    with b1, st.container(border=True):
        st.metric(
            "Recoverable by re-encoding",
            fmt_size(total),
            delta=f"{len(candidates)} series · H.264 or older → HEVC",
            delta_color="green",
            delta_arrow="off",
        )
    with b2, st.container(border=True):
        st.metric(
            "From outliers only",
            fmt_size(outlier_saving),
            delta=f"{old_codec_outliers} of {len(outliers)} outliers are in older codecs",
            delta_color="off",
            delta_arrow="off",
        )
    with b3, st.container(border=True):
        before = after = None
        if ov.trend is not None and ov.free_gb is not None and total:
            before = ov.trend.runway(ov.free_gb)
            after = ov.trend.runway(ov.free_gb + total)
        if before is not None and after is not None:
            st.metric(
                "Extends disk runway by",
                fmt_months(after.days - before.days),
                delta=f"{fmt_month(before.date)} → {fmt_month(after.date)}",
                delta_color="green",
                delta_arrow="off",
            )
        else:
            st.metric(
                "Extends disk runway by",
                "—",
                help="Needs savings, disk data and at least 3 analyses over more than a day",
            )

    head, action = st.columns([4, 1], vertical_alignment="center")
    head.header("Re-encode candidates", anchor=False)
    if len(candidates):
        action.download_button(
            "Download CSV",
            candidates.to_csv(index=False).encode("utf-8"),
            "reencode_candidates.csv",
            "text/csv",
            icon=":material/download:",
            width="stretch",
        )
        st.dataframe(
            candidates,
            hide_index=True,
            height=min(len(candidates), 10) * 32 + 38,
            row_height=32,
            column_config={
                "Saving (GB)": st.column_config.ProgressColumn(
                    "Potential saving",
                    format="%.1f GB",
                    min_value=0,
                    max_value=float(candidates["Saving (GB)"].max()),
                    color="green",
                ),
            },
        )
        st.caption(
            "Conservative: each series is assumed to end up at the upper quartile MB/min of "
            "your own HEVC/AV1 series at the same resolution, never below half its current "
            "size. HEVC/AV1 series are excluded."
        )
    else:
        st.caption("No series in an older codec would free at least 1 GB by re-encoding to HEVC.")

    z = st.session_state.get("analysis_z")
    unit = METRIC_UNITS.get(metric, "MB/ep")
    detail = f" above z {z:.1f}" if z else ""
    st.header(f"Outliers · {len(outliers)} series{detail} in {unit}", anchor=False)
    table_df = outliers_table(df, metric, result.stats.get("mean"))
    if len(table_df):
        view = table_df.drop(columns=["Codec"]).assign(Kind=as_pills(table_df["Kind"]))
        table(
            color_text(view, {"Z": NEGATIVE}),
            {
                "Kind": pill_column("Kind", KIND_PILLS),
                "Why": st.column_config.TextColumn(width="large"),
            },
            rows=12,
        )
    else:
        st.caption("No outliers.")


def _series_tab(result: AnalysisResult) -> None:
    df = result.analysis_df
    detail = "primary_codec" in df and (df["primary_codec"] != "Unknown").any()
    f1, f2, f3, f4 = st.columns([3, 2, 2, 1.2], vertical_alignment="bottom")
    search = f1.text_input(
        "Search",
        placeholder="Search series",
        icon=":material/search:",
        key="tbl_search",
        label_visibility="collapsed",
    )
    qualities = codecs = None
    if detail:
        q_opts = sorted(df["primary_quality"].unique())
        c_opts = codec_order(list(df["primary_codec"].unique()))
        qualities = f2.multiselect(
            "Quality",
            q_opts,
            placeholder="Quality: all",
            key="tbl_quality",
            label_visibility="collapsed",
        )
        codecs = f3.multiselect(
            "Codec",
            c_opts,
            placeholder="Codec: all",
            key="tbl_codec",
            label_visibility="collapsed",
        )
    only_outliers = f4.toggle("Outliers only", key="tbl_outliers")

    view = df
    if search:
        view = view[view["title"].str.contains(search, case=False, na=False)]
    if qualities:
        view = view[view["primary_quality"].isin(qualities)]
    if codecs:
        view = view[view["primary_codec"].isin(codecs)]
    if only_outliers:
        view = view[view["is_outlier"]]
    view = view.sort_values("z_score", ascending=False)

    st.caption(f"Showing {len(view):,} of {len(df):,} series · sorted by z-score")
    columns = {
        "title": "Series",
        "primary_quality": "Quality",
        "primary_codec": "Codec",
        "episode_count": "Episodes",
        "total_size_gb": "Size (GB)",
        "avg_size_mb": "Avg MB",
        "mb_per_min": "MB/min",
        "z_score": "Z",
        "is_outlier": "Outlier",
    }
    if not detail:
        for col in ("primary_quality", "primary_codec", "mb_per_min"):
            columns.pop(col)
    columns = {k: v for k, v in columns.items() if k in view}
    out = view[list(columns)].rename(columns=columns)
    for col in ("Size (GB)", "Avg MB", "MB/min"):
        if col in out:
            out[col] = out[col].round(1)
    out["Z"] = out["Z"].round(2)
    st.dataframe(
        out,
        hide_index=True,
        height=460,
        row_height=32,
        column_config={"Outlier": st.column_config.CheckboxColumn("Outlier", disabled=True)},
    )


def _charts_tab(result: AnalysisResult) -> None:
    df = result.analysis_df
    metric = result.stats.get("metric", METRIC_PER_EPISODE)
    left, right = st.columns([3, 2])
    with left:
        st.header(f"Top series by {METRIC_LABELS[metric]}", anchor=False)
        top = df.nlargest(20, metric).iloc[::-1]
        fig = go.Figure()
        for flag, name, color in ((True, "Outlier", NEGATIVE), (False, "Normal", ACCENT)):
            part = top[top["is_outlier"] == flag]
            fig.add_trace(
                go.Bar(
                    y=part["title"],
                    x=part[metric],
                    orientation="h",
                    name=name,
                    marker_color=color,
                    hovertemplate=f"%{{y}}: %{{x:.1f}} {METRIC_UNITS[metric]}<extra></extra>",
                )
            )
        fig.update_layout(
            height=560,
            margin=dict(l=0, r=0, t=8, b=0),
            legend=dict(orientation="h", y=1.02, x=0),
            yaxis=dict(categoryorder="array", categoryarray=list(top["title"])),
        )
        st.plotly_chart(fig, config={"displayModeBar": False})
    with right:
        st.header("Storage by codec", anchor=False)
        if "primary_codec" not in df or (df["primary_codec"] == "Unknown").all():
            st.caption("Codec data needs a full analysis.")
            return
        by_codec = (
            df.groupby("primary_codec")
            .agg(series=("title", "count"), gb=("total_size_gb", "sum"))
            .reset_index()
        )
        by_codec = by_codec.set_index("primary_codec").loc[
            codec_order(list(by_codec["primary_codec"]))
        ]
        by_codec = by_codec.reset_index()
        share_bar(by_codec, "primary_codec", "gb")
        total = by_codec["gb"].sum() or 1
        table(
            pd.DataFrame(
                {
                    "Codec": by_codec["primary_codec"],
                    "Series": by_codec["series"],
                    "TB": (by_codec["gb"] / 1024).round(2),
                    "%": (by_codec["gb"] / total * 100).round(0).astype(int),
                }
            )
        )


def _episodes_tab(result: AnalysisResult) -> None:
    files = result.episodefile_df
    df = result.analysis_df
    if files is None or len(files) == 0:
        st.info(
            "Per-episode detail appears right after you run a full analysis on your own library."
            if demo_enabled()
            else "Per-episode detail is only available right after a full analysis."
        )
        return
    titles = sorted(df["title"].tolist())
    title = st.selectbox("Series", titles, key="ep_series")
    series_id = int(df.loc[df["title"] == title, "series_id"].iloc[0])
    eps = files[files["series_id"] == series_id].copy()
    if len(eps) == 0:
        st.info("No episode files for this series.")
        return
    eps["size_mb"] = eps["size_bytes"] / 1024**2
    eps["mb_per_min"] = eps["size_mb"] / eps["runtime_minutes"]
    eps = eps.sort_values("size_mb", ascending=False)

    m1, m2, m3, _ = st.columns([1, 1, 1, 3])
    m1.metric("Episodes", len(eps))
    m2.metric("Avg size", f"{eps['size_mb'].mean():,.0f} MB")
    m3.metric("Total", fmt_size(eps["size_mb"].sum() / 1024))

    out = pd.DataFrame(
        {
            "File": eps["relative_path"].map(lambda p: p.split("/")[-1] if p else "—"),
            "Season": eps["season_number"],
            "Quality": eps["quality"],
            "Codec": eps["video_codec"],
            "Min": eps["runtime_minutes"].round(0),
            "Size (MB)": eps["size_mb"].round(0),
            "MB/min": eps["mb_per_min"].round(1),
        }
    )
    st.dataframe(out, hide_index=True, height=420, row_height=32)
