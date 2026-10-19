"""
Charts and tables reused across pages.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

STORAGE_COLOR = "#3498db"


def storage_evolution_chart(trends: pd.DataFrame, filled: bool = False, height: int = 400) -> None:
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=trends["analysis_date"],
            y=trends["total_storage_gb"].round(2),
            mode="lines+markers",
            name="Total Storage (GB)",
            line=dict(color=STORAGE_COLOR, width=3),
            fill="tozeroy" if filled else None,
            fillcolor="rgba(52,152,219,0.1)" if filled else None,
        )
    )
    fig.update_layout(xaxis_title="Date", yaxis_title="Total Storage (GB)", height=height)
    st.plotly_chart(fig)


def analyses_table(trends: pd.DataFrame) -> None:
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
    disp.columns = ["Date", "Series", "Episodes", "Storage (GB)", "Avg MB/ep", "Outliers"]
    st.dataframe(disp.sort_values("Date", ascending=False))


def storage_change_metric(label: str, change_gb: float) -> None:
    """Storage growth is shown in red and freed space in green."""
    st.metric(
        label,
        f"{abs(change_gb):.2f} GB",
        delta=f"{change_gb:+.2f} GB",
        delta_color="inverse",
    )
