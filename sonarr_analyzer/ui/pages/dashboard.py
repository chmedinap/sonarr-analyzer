import streamlit as st

from sonarr_analyzer.ui.components import (
    analyses_table,
    storage_change_metric,
    storage_evolution_chart,
)
from sonarr_analyzer.ui.resources import get_history_db
from sonarr_analyzer.ui.session import current_instance, current_user


def render() -> None:
    st.title("🏠 Dashboard")
    user_id = current_user()["id"]
    inst = current_instance()
    db = get_history_db()

    dates = db.get_analysis_dates(user_id, inst)
    if not dates:
        st.info("📭 No analysis data yet. Go to **🔍 Analysis** to run your first analysis.")
        return

    latest_summary = db.get_summary(user_id, dates[0], inst) or {}
    trends = db.get_global_trends(user_id, inst)

    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.metric("Total Series", latest_summary.get("total_series", 0))
    with col2:
        st.metric("Total Episodes", f"{latest_summary.get('total_episodes', 0):,}")
    with col3:
        st.metric("Total Storage", f"{latest_summary.get('total_storage_gb', 0):.2f} GB")
    with col4:
        st.metric("Avg Size/Ep", f"{latest_summary.get('mean_avg_size_mb', 0):.2f} MB")
    with col5:
        st.metric("Outliers", latest_summary.get("outlier_count", 0))

    info = f"**Latest analysis:** {dates[0][:16]}  ·  **Instance:** `{inst}`"
    if latest_summary.get("disk_free_gb") is not None:
        info += (
            f"  ·  **Library disks:** {latest_summary['disk_free_gb'] / 1024:.2f} TB free of "
            f"{latest_summary['disk_total_gb'] / 1024:.2f} TB"
        )
    st.markdown(info)
    st.markdown("---")

    if len(dates) >= 2:
        comparison = db.compare_dates(user_id, dates[1], dates[0], inst)
        if comparison is not None:
            new_s = len(comparison[comparison["status"] == "new"])
            removed_s = len(comparison[comparison["status"] == "removed"])

            st.subheader("📊 Since Previous Analysis")
            dc1, dc2, dc3, dc4 = st.columns(4)
            with dc1:
                st.metric("New Series", new_s, delta=f"+{new_s}" if new_s else None)
            with dc2:
                st.metric(
                    "Removed Series",
                    removed_s,
                    delta=f"-{removed_s}" if removed_s else None,
                    delta_color="inverse",
                )
            with dc3:
                storage_change_metric("Storage Change", comparison["size_change_gb"].sum())
            with dc4:
                prev_summary = db.get_summary(user_id, dates[1], inst)
                if prev_summary:
                    latest_outliers = latest_summary.get("outlier_count", 0)
                    outlier_delta = latest_outliers - prev_summary.get("outlier_count", 0)
                    st.metric(
                        "Outlier Change",
                        latest_outliers,
                        delta=f"{outlier_delta:+d}" if outlier_delta != 0 else None,
                        delta_color="inverse",
                    )

            st.subheader("🔝 Top 5 Storage Changes")
            top5 = comparison.nlargest(5, "size_change_gb")[
                ["series_title", "size_change_gb", "episodes_change", "status"]
            ]
            top5["size_change_gb"] = top5["size_change_gb"].round(2)
            top5.columns = ["Series", "Size Change (GB)", "Episode Change", "Status"]
            st.dataframe(top5)

    st.markdown("---")

    if trends is not None and len(trends) > 1:
        st.subheader("📈 Storage Evolution")
        storage_evolution_chart(trends, filled=True, height=350)

    st.subheader("📅 All Analyses")
    if trends is not None and len(trends) > 0:
        analyses_table(trends)
